from django.test import SimpleTestCase

from assistant.think import ThinkTagFilter


def run_filter(chunks):
    think_filter = ThinkTagFilter()
    return "".join(think_filter.feed(chunk) for chunk in chunks) + think_filter.flush()


class ThinkTagFilterTests(SimpleTestCase):
    def test_passes_through_text_without_tags(self):
        self.assertEqual(run_filter(["Hello ", "world"]), "Hello world")

    def test_strips_think_block(self):
        self.assertEqual(run_filter(["<think>reasoning</think>Answer"]), "Answer")

    def test_strips_tags_split_across_chunks(self):
        chunks = ["<thi", "nk>secret plan</th", "ink>", "Visible ", "answer"]
        self.assertEqual(run_filter(chunks), "Visible answer")

    def test_one_character_chunks(self):
        self.assertEqual(run_filter(list("<think>x</think>ok")), "ok")

    def test_drops_unterminated_think_on_flush(self):
        self.assertEqual(run_filter(["Before<think>never closed"]), "Before")

    def test_keeps_lookalike_text(self):
        self.assertEqual(run_filter(["a < b and <thinking> is not a tag"]), "a < b and <thinking> is not a tag")

    def test_holds_back_possible_partial_tag_until_resolved(self):
        think_filter = ThinkTagFilter()
        # "<th" could be the start of "<think>", so it must not be emitted yet.
        first = think_filter.feed("abc<th")
        self.assertNotIn("<", first)
        rest = think_filter.feed("e end") + think_filter.flush()
        self.assertEqual(first + rest, "abc<the end")
