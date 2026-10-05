"""Picks a category for a transaction from its description.

Layers, first confident answer wins:
1. rules    - the user's own CategorizationRules (explicit intent);
2. history  - the category the user gave this merchant before, matched
              exactly or fuzzily with rapidfuzz ("STARBCKS #881" ~ "STARBUCKS");
3. keyword  - the built-in merchant/keyword catalog, creating the default
              category for the user the first time it's needed;
4. model    - a per-user scikit-learn text classifier trained on the user's
              categorized transactions, for merchants none of the above know.

Build one Categorizer per batch (an import, a re-run): it loads rules,
history and the model once instead of per transaction.
"""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal

from rapidfuzz import fuzz, process

from ..models import CategorizationRule, Category, Transaction
from .category_catalog import CATALOG, CatalogCategory
from .merchant import merchant_key, normalize_text

Source = Transaction.CategorySource

HISTORY_MATCH_SCORE = 90
KEYWORD_FUZZY_SCORE = 90
KEYWORD_FUZZY_MIN_LENGTH = 6
MODEL_MIN_EXAMPLES = 10
MODEL_MIN_CONFIDENCE = 0.4
MODEL_MIN_MARGIN = 0.2  # over the runner-up category
MODEL_MAX_EXAMPLES = 5000
# Only labels the user stands behind. Keyword-layer guesses would teach the
# model the catalog's mistakes and, worse, shared tokens like the user's home
# town ("TEXARKANA TX"), so every unknown local merchant became "Dining".
MODEL_TRAINING_SOURCES = [Source.NONE, Source.MANUAL, Source.RULE, Source.HISTORY]


@dataclass
class Suggestion:
    category: Category | None = None
    source: str = Source.NONE


def _compile_catalog():
    keyword_to_entry = {}
    for entry in CATALOG:
        for keyword in entry.keywords:
            keyword_to_entry.setdefault(normalize_text(keyword), entry)
    # Longest first so "uber eats" is tried before "uber" at the same position.
    alternation = "|".join(re.escape(k) for k in sorted(keyword_to_entry, key=len, reverse=True))
    pattern = re.compile(rf"(?<![a-z0-9])(?:{alternation})(?![a-z0-9])")
    fuzzy_words = [k for k in keyword_to_entry if " " not in k and len(k) >= KEYWORD_FUZZY_MIN_LENGTH]
    return keyword_to_entry, pattern, fuzzy_words


_KEYWORDS, _KEYWORD_RE, _FUZZY_KEYWORDS = _compile_catalog()


def catalog_match(description: str, amount: Decimal | None = None) -> CatalogCategory | None:
    """The catalog entry whose longest keyword appears in the description,
    falling back to a fuzzy match of single words (typos, truncation)."""
    text = normalize_text(description)
    inflow = amount is None or amount > 0
    matches = [m.group(0) for m in _KEYWORD_RE.finditer(text)]
    for keyword in sorted(matches, key=len, reverse=True):
        entry = _KEYWORDS[keyword]
        if inflow or not entry.inflow_only:
            return entry
    for word in text.split():
        if len(word) < KEYWORD_FUZZY_MIN_LENGTH:
            continue
        # Typos and truncation keep the start of a word; requiring the same
        # first letters stops "mobile" passing for "tmobile".
        candidates = [k for k in _FUZZY_KEYWORDS if k[:3] == word[:3]]
        found = process.extractOne(word, candidates, scorer=fuzz.ratio, score_cutoff=KEYWORD_FUZZY_SCORE)
        if found and (inflow or not _KEYWORDS[found[0]].inflow_only):
            return _KEYWORDS[found[0]]
    return None


def _model_text(description: str, amount) -> str:
    direction = "inflow" if amount is not None and amount > 0 else "outflow"
    return f"{merchant_key(description)} | {normalize_text(description)} | {direction}"


class Categorizer:
    def __init__(self, owner):
        self.owner = owner
        self.rules = list(
            CategorizationRule.objects.filter(owner=owner, is_active=True).select_related("category")
        ) if owner else []
        self._categories = None
        self._history = None
        self._model = None
        self._model_trained = False

    # -- layers -------------------------------------------------------------

    def suggest(self, description: str, amount: Decimal | None = None) -> Suggestion:
        if not self.owner or not description:
            return Suggestion()
        for rule in self.rules:
            if rule.matches(description):
                return Suggestion(rule.category, Source.RULE)
        for layer in (self._from_history, self._from_catalog, self._from_model):
            suggestion = layer(description, amount)
            if suggestion.category:
                return suggestion
        return Suggestion()

    def _from_history(self, description, amount) -> Suggestion:
        history = self._load_history()
        key = merchant_key(description)
        if not key or not history:
            return Suggestion()
        if key not in history:
            found = process.extractOne(key, list(history), scorer=fuzz.token_sort_ratio, score_cutoff=HISTORY_MATCH_SCORE)
            if not found:
                return Suggestion()
            key = found[0]
        return Suggestion(self._category_by_id(history[key]), Source.HISTORY)

    def _from_catalog(self, description, amount) -> Suggestion:
        entry = catalog_match(description, amount)
        return Suggestion(self._category_for(entry), Source.KEYWORD) if entry else Suggestion()

    def _from_model(self, description, amount) -> Suggestion:
        model = self._load_model()
        if model is None:
            return Suggestion()
        probabilities = model.predict_proba([_model_text(description, amount)])[0]
        best = probabilities.argmax()
        runner_up = sorted(probabilities)[-2]
        # A near tie between two categories is a guess, however high the top
        # score looks when the user only has a couple of categories.
        if probabilities[best] < MODEL_MIN_CONFIDENCE or probabilities[best] - runner_up < MODEL_MIN_MARGIN:
            return Suggestion()
        return Suggestion(self._category_by_id(int(model.classes_[best])), Source.MODEL)

    # -- lazily loaded state ------------------------------------------------

    def _load_categories(self) -> dict[int, Category]:
        if self._categories is None:
            self._categories = {c.id: c for c in Category.objects.filter(owner=self.owner)}
        return self._categories

    def _category_by_id(self, category_id: int) -> Category | None:
        return self._load_categories().get(category_id)

    def _category_for(self, entry: CatalogCategory) -> Category:
        """The user's category for a catalog entry: an existing one with the
        same name or a known alias, else the default, created now."""
        names = {name.lower() for name in (entry.name, *entry.aliases)}
        categories = self._load_categories().values()
        existing = next((c for c in categories if c.name.lower() == entry.name.lower()), None) or next(
            (c for c in categories if c.name.lower() in names), None
        )
        if existing:
            return existing
        category, _ = Category.objects.get_or_create(
            owner=self.owner, parent=None, name=entry.name, defaults={"kind": entry.kind}
        )
        self._categories[category.id] = category
        return category

    def _load_history(self) -> dict[str, int]:
        """merchant key -> the category the user most often chose by hand."""
        if self._history is None:
            votes = defaultdict(Counter)
            manual = Transaction.objects.filter(
                account__owner=self.owner, category_source=Source.MANUAL, category__isnull=False
            ).exclude(merchant_key="")
            for key, category_id in manual.values_list("merchant_key", "category_id"):
                votes[key][category_id] += 1
            self._history = {key: counter.most_common(1)[0][0] for key, counter in votes.items()}
        return self._history

    def _load_model(self):
        if self._model_trained:
            return self._model
        self._model_trained = True
        labelled = list(
            Transaction.objects.filter(
                account__owner=self.owner,
                category__isnull=False,
                category_source__in=MODEL_TRAINING_SOURCES,
            )
            .order_by("-date", "-id")
            .values_list("description", "amount", "category_id")[:MODEL_MAX_EXAMPLES]
        )
        if len(labelled) < MODEL_MIN_EXAMPLES or len({row[2] for row in labelled}) < 2:
            return None

        # Imported here: scikit-learn takes ~1s to import and most requests
        # (and every categorization the first three layers settle) never need it.
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import make_pipeline

        model = make_pipeline(
            TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), sublinear_tf=True),
            LogisticRegression(max_iter=1000, C=10.0),
        )
        model.fit([_model_text(d, a) for d, a, _ in labelled], [c for _, _, c in labelled])
        self._model = model
        return model


def categorize(description: str, owner, amount: Decimal | None = None) -> Category | None:
    """One-off convenience; batch callers should reuse a Categorizer."""
    return Categorizer(owner).suggest(description, amount).category


def apply_to_similar(transaction: Transaction) -> int:
    """After the user categorizes a transaction by hand, files the owner's
    other transactions from the same merchant the same way, except ones the
    user also set by hand. Returns how many changed."""
    if not transaction.category_id or not transaction.merchant_key:
        return 0
    return (
        Transaction.objects.filter(account__owner=transaction.account.owner, merchant_key=transaction.merchant_key)
        .exclude(pk=transaction.pk)
        .exclude(category_source=Source.MANUAL)
        .exclude(category_id=transaction.category_id)
        .update(category=transaction.category, category_source=Source.HISTORY)
    )


def auto_categorize(owner, recheck_automatic: bool = False) -> dict:
    """Runs the categorizer over the owner's uncategorized transactions (and,
    with recheck_automatic, over ones it categorized before - not ones the
    user or a rule set). Returns {"checked": n, "categorized": m}."""
    queryset = Transaction.objects.filter(account__owner=owner)
    if recheck_automatic:
        queryset = queryset.filter(
            category__isnull=True
        ) | queryset.filter(category_source__in=[Source.HISTORY, Source.KEYWORD, Source.MODEL])
    else:
        queryset = queryset.filter(category__isnull=True)

    categorizer = Categorizer(owner)
    checked = categorized = 0
    for transaction in queryset.only("id", "description", "amount", "category_id", "category_source"):
        checked += 1
        suggestion = categorizer.suggest(transaction.description, transaction.amount)
        if suggestion.category and (
            suggestion.category.id != transaction.category_id or suggestion.source != transaction.category_source
        ):
            transaction.category, transaction.category_source = suggestion.category, suggestion.source
            transaction.save(update_fields=["category", "category_source"])
        if suggestion.category:
            categorized += 1
    return {"checked": checked, "categorized": categorized}
