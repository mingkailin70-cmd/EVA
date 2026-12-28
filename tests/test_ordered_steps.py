import unittest
from ports.web.ordered_steps import observations


class OrderedStepsTest(unittest.TestCase):
    def test_unique_item_and_source_coordinates(self):
        html = '<ol start="4">\n<li>Read</li>\n<li>Check</li></ol>'
        self.assertEqual(observations(html)["Check"], dict(number=5, line=3, column=1))
        self.assertEqual(observations(html+html), {})

    def test_no_guessing_visual_or_nested_numbers(self):
        for attrs in ("reversed", "start=0", "type=i", "hidden", "class=x"):
            self.assertFalse(observations(f"<ol {attrs}><li>Read</li></ol>"))
        for item in ("<li hidden>Read</li>", "<li value=3>Read</li>",
                     "<li>Read<ul><li>Next</li></ul></li>"):
            self.assertFalse(observations("<ol>"+item+"</ol>"))
