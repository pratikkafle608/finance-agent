"""Built-in categories and the merchant/keyword vocabulary that signals them.

Used when the user has no rule or history for a description yet. Each entry
maps a default category name to its kind, other names a user may already
have for it (so their "Food" is reused instead of adding "Dining"), and
lowercase keywords matched as whole words against the description.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class CatalogCategory:
    name: str
    kind: str  # Category.Kind value
    aliases: tuple[str, ...]
    keywords: tuple[str, ...]
    # Income keywords like "deposit" only mean income when money came in.
    inflow_only: bool = False


CATALOG = [
    CatalogCategory(
        "Income", "income", ("salary", "paycheck", "wages"),
        ("payroll", "salary", "paycheck", "direct dep", "direct deposit", "wages", "dividend", "interest paid",
         "interest earned", "deposit", "mobile deposit", "tax refund", "bonus", "stipend", "pension",
         "cash back reward", "cashback", "rewards redemption"),
        inflow_only=True,
    ),
    CatalogCategory(
        "Housing", "expense", ("rent", "mortgage", "home"),
        ("rent", "mortgage", "apartments", "apartment", "property management", "hoa", "landlord", "lease"),
    ),
    CatalogCategory(
        "Utilities", "expense", ("bills", "utility"),
        ("electric", "electricity", "power", "energy", "water", "sewer", "utility", "utilities", "comcast",
         "xfinity", "verizon", "at&t", "att", "t-mobile", "tmobile", "spectrum", "internet", "broadband",
         "pg&e", "con edison", "duke energy", "airtel", "jio", "vodafone"),
    ),
    CatalogCategory(
        "Groceries", "expense", ("grocery", "supermarket"),
        ("whole foods", "trader joe", "trader joes", "kroger", "safeway", "aldi", "costco", "publix", "heb",
         "wegmans", "albertsons", "food lion", "giant eagle", "sprouts", "grocery", "groceries", "supermarket",
         "tesco", "sainsbury", "sainsburys", "lidl", "rewe", "edeka", "asda", "morrisons", "waitrose",
         "bigbasket", "blinkit", "zepto", "instacart", "dmart"),
    ),
    CatalogCategory(
        "Dining", "expense", ("food", "food & drink", "restaurants", "eating out", "coffee"),
        ("restaurant", "cafe", "coffee", "starbucks", "dunkin", "mcdonalds", "mcdonald", "chipotle", "subway",
         "pizza", "burger", "taco bell", "kfc", "wendys", "chick-fil-a", "chick fil a", "panera", "domino",
         "dominos", "doordash", "uber eats", "ubereats", "grubhub", "postmates", "swiggy", "zomato",
         "deliveroo", "just eat", "pret", "pret a manger", "grill", "diner", "bistro", "sushi", "bakery",
         "bar", "pub", "tavern", "blue bottle", "tim hortons", "costa", "nandos", "five guys", "shake shack",
         "kitchen", "eatery", "cafeteria", "deli", "taco", "tacos", "wings", "bbq", "olive garden", "whataburger",
         "sonic drive", "jack in the box", "popeyes", "raising cane", "wingstop", "in n out", "panda express",
         "vending", "canteen", "7 eleven", "7 11", "seven eleven", "mexican food", "food truck", "coldstone",
         "cold stone", "ice cream", "donuts", "quickstop", "quick stop"),
    ),
    CatalogCategory(
        "Transportation", "expense", ("transport", "travel & transport", "auto", "car", "gas", "fuel"),
        ("uber", "lyft", "taxi", "cab", "metro", "transit", "mta", "bart", "parking", "toll", "tolls", "ola",
         "rapido", "train", "amtrak", "railway", "irctc", "bus", "shell", "chevron", "exxon", "exxonmobil",
         "mobil", "bp", "valero", "arco", "sunoco", "speedway", "fuel", "petrol", "gas station", "ev charging",
         "tesla supercharger", "car wash", "jiffy lube", "dmv", "oyster", "tfl", "autozone", "o'reilly auto",
         "advance auto", "buc ee's", "buc ees", "pilot travel", "loves travel", "circle k", "racetrac", "qt",
         "quiktrip", "wawa", "murphy usa"),
    ),
    CatalogCategory(
        "Shopping", "expense", ("shops", "retail", "general merchandise"),
        ("amazon", "amzn", "target", "walmart", "ebay", "etsy", "best buy", "ikea", "flipkart", "myntra",
         "home depot", "lowes", "macys", "nordstrom", "tj maxx", "marshalls", "zara", "h&m", "uniqlo",
         "nike", "apple store", "argos", "kohls", "wayfair", "shein", "temu", "aliexpress", "wal mart",
         "wm supercenter", "walmart supercenter", "supercenter", "dollar general", "dollar tree", "family dollar",
         "sams club", "bj's"),
    ),
    CatalogCategory(
        "Subscriptions & Entertainment", "expense", ("entertainment", "subscriptions", "streaming"),
        ("netflix", "spotify", "hulu", "disney", "disney plus", "youtube premium", "prime video", "hbo",
         "max.com", "apple.com bill", "apple music", "icloud", "steam", "playstation", "xbox", "nintendo",
         "cinema", "amc", "regal", "theater", "theatre", "ticketmaster", "audible", "patreon", "hotstar",
         "google workspace", "google storage", "google one", "microsoft", "adobe", "dropbox", "github", "openai",
         "chatgpt", "cinemark", "epic games", "golf", "topgolf", "top golf", "arcade", "bowling", "museum", "zoo", "concert"),
    ),
    CatalogCategory(
        "Health & Fitness", "expense", ("health", "medical", "fitness", "gym", "pharmacy"),
        ("pharmacy", "cvs", "walgreens", "rite aid", "doctor", "dental", "dentist", "clinic", "hospital",
         "medical", "optometrist", "health", "gym", "fitness", "planet fitness", "equinox", "peloton",
         "yoga", "boots", "apollo pharmacy"),
    ),
    CatalogCategory(
        "Personal Care", "expense", ("beauty", "self care"),
        ("salon", "barber", "barbershop", "haircut", "cuts", "spa", "nails", "nail", "ulta", "sephora", "massage"),
    ),
    CatalogCategory(
        "Insurance", "expense", (),
        ("insurance", "geico", "state farm", "progressive", "allstate", "liberty mutual", "lic", "aviva"),
    ),
    CatalogCategory(
        "Travel", "expense", ("vacation", "trips"),
        ("airline", "airlines", "airways", "delta air", "united airlines", "american airlines", "southwest",
         "jetblue", "ryanair", "easyjet", "indigo", "marriott", "hilton", "hyatt", "airbnb", "expedia",
         "booking.com", "hotel", "hotels", "motel", "makemytrip"),
    ),
    CatalogCategory(
        "Education", "expense", ("school", "tuition"),
        ("tuition", "university", "college", "school", "coursera", "udemy", "edx", "textbook", "chegg"),
    ),
    CatalogCategory(
        "Gifts & Donations", "expense", ("donations", "charity", "gifts"),
        ("donation", "charity", "gofundme", "red cross", "unicef", "church", "tithe"),
    ),
    CatalogCategory(
        "Fees & Charges", "expense", ("fees", "bank fees"),
        ("fee", "overdraft", "service charge", "late fee", "annual fee", "finance charge", "interest charge",
         "foreign transaction"),
    ),
    CatalogCategory(
        "Cash & ATM", "expense", ("cash", "atm"),
        ("atm", "cash withdrawal", "atm withdrawal"),
    ),
    CatalogCategory(
        "Transfers", "expense", ("transfer",),
        ("transfer", "xfer", "zelle", "venmo", "cash app", "wise", "remitly", "western union", "neft", "imps",
         "to savings", "from savings", "credit card payment", "autopay", "card payment", "pymt",
         "payment thank you", "payment received", "epayment"),
    ),
    CatalogCategory(
        "Taxes", "expense", ("tax",),
        ("irs", "tax payment", "hmrc", "income tax", "property tax", "franchise tax"),
    ),
]  # fmt: skip
