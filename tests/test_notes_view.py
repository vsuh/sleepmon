import unittest

from app.note_template import NOTES_TEMPLATE
from app.notes_view import ensure_dataview_block, join_dataview, split_dataview

BLOCK = '```dataview\ntable without id\nsleep_hours as "Сон",\nchoice(alco, "✔️", "&nbsp;") as "А"\n\nWHERE file.path = this.file.path\n```'


class SplitDataviewTests(unittest.TestCase):
    def test_block_only(self):
        self.assertEqual(split_dataview(BLOCK), (BLOCK, ""))

    def test_block_then_user_text(self):
        self.assertEqual(split_dataview(f"{BLOCK}\n\nмоя заметка\nвторая строка"), (BLOCK, "моя заметка\nвторая строка"))

    def test_user_text_before_the_block(self):
        self.assertEqual(split_dataview(f"сначала текст\n\n{BLOCK}\n"), (BLOCK, "сначала текст"))

    def test_text_on_both_sides_is_kept_together(self):
        self.assertEqual(split_dataview(f"до\n\n{BLOCK}\n\nпосле"), (BLOCK, "до\n\nпосле"))

    def test_no_block(self):
        self.assertEqual(split_dataview("просто текст"), ("", "просто текст"))
        self.assertEqual(split_dataview(""), ("", ""))
        self.assertEqual(split_dataview(None), ("", ""))

    def test_other_code_fences_are_not_dataview(self):
        text = "```python\nprint(1)\n```"
        self.assertEqual(split_dataview(text), ("", text))

    def test_crlf_is_normalised(self):
        crlf = f"{BLOCK}\n\nстрока 1\nстрока 2".replace("\n", "\r\n")
        self.assertEqual(split_dataview(crlf), (BLOCK, "строка 1\nстрока 2"))

    def test_only_the_first_block_is_taken(self):
        second = '```dataview\nlist\n```'
        self.assertEqual(split_dataview(f"{BLOCK}\n\n{second}"), (BLOCK, second))


class JoinDataviewTests(unittest.TestCase):
    def test_block_goes_first(self):
        self.assertEqual(join_dataview(BLOCK, "текст"), f"{BLOCK}\n\nтекст")

    def test_empty_text_gives_the_block_alone(self):
        self.assertEqual(join_dataview(BLOCK, ""), BLOCK)
        self.assertEqual(join_dataview(BLOCK, "  \n"), BLOCK)

    def test_no_block_gives_the_text(self):
        self.assertEqual(join_dataview("", "текст"), "текст")
        self.assertEqual(join_dataview("", None), "")

    def test_form_line_endings_are_normalised(self):
        self.assertEqual(join_dataview(BLOCK, "a\r\nb"), f"{BLOCK}\n\na\nb")

    def test_round_trip(self):
        original = f"{BLOCK}\n\nнапример так"
        block, text = split_dataview(original)
        self.assertEqual(join_dataview(block, text), original)


class EnsureDataviewBlockTests(unittest.TestCase):
    def test_adds_template_to_empty_body(self):
        self.assertEqual(ensure_dataview_block("", NOTES_TEMPLATE), NOTES_TEMPLATE)

    def test_adds_template_in_front_of_user_text(self):
        self.assertEqual(
            ensure_dataview_block("моя заметка", NOTES_TEMPLATE),
            f"{NOTES_TEMPLATE}\n\nмоя заметка",
        )

    def test_keeps_existing_block_unchanged(self):
        body = f"{BLOCK}\n\nмоя заметка"
        self.assertEqual(ensure_dataview_block(body, NOTES_TEMPLATE), body)

    def test_does_not_duplicate_the_template(self):
        body = f"{NOTES_TEMPLATE}\n\nмоя заметка"
        self.assertEqual(ensure_dataview_block(body, NOTES_TEMPLATE), body)


if __name__ == "__main__":
    unittest.main()
