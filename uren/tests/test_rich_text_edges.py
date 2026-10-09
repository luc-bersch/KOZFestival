"""De opgemaakte tekst van de tegoedenpagina: wat er nog net doorheen zou glippen.

De tekst wordt door een beheerder ingevoerd en aan elke vrijwilliger getoond.
Naast de gewone gevallen in ``test_customization``: geneste en zelfsluitende
tags, links met een verstopt schema, en tags die nooit of te vaak sluiten.
"""

from django.test import SimpleTestCase

from uren.rich_text import sanitize_credits_html


class RichTextEdgeTests(SimpleTestCase):
    def test_only_web_and_mail_links_keep_their_target(self):
        cases = {
            '<a href="https://example.nl/info">x</a>': '<a href="https://example.nl/info" rel="noopener noreferrer">x</a>',
            '<a href=" mailto:bestuur@example.nl ">x</a>': '<a href="mailto:bestuur@example.nl" rel="noopener noreferrer">x</a>',
            '<a href=" JaVaScRiPt:alert(1)">x</a>': "<a>x</a>",
            '<a href="data:text/html;base64,PHNjcmlwdD4=">x</a>': "<a>x</a>",
            '<a href="//elders.example/pad">x</a>': "<a>x</a>",
            '<a href="https://example.nl/?a=1&quot;onmouseover=&quot;x">x</a>':
                '<a href="https://example.nl/?a=1&quot;onmouseover=&quot;x" rel="noopener noreferrer">x</a>',
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(sanitize_credits_html(source), expected)

    def test_nested_active_content_stays_suppressed_until_it_is_really_closed(self):
        sanitized = sanitize_credits_html(
            "<p>voor<object><embed><object>binnen</object>nog binnen</embed>ook binnen</object>na</p>"
        )
        self.assertEqual(sanitized, "<p>voorna</p>")

    def test_self_closing_tags(self):
        self.assertEqual(sanitize_credits_html("<p>a<br/>b</p>"), "<p>a<br>b</p>")
        self.assertEqual(sanitize_credits_html("<p>a<strong/>b</p>"), "<p>a<strong></strong>b</p>")
        self.assertEqual(sanitize_credits_html("<p>a<script/>b<img src=x onerror=alert(1) />c</p>"), "<p>abc</p>")

    def test_stray_and_missing_end_tags_cannot_break_the_page(self):
        self.assertEqual(sanitize_credits_html("<p>tekst</strong></em></p></div>"), "<p>tekst</p>")
        self.assertEqual(sanitize_credits_html("<ul><li><strong>open"), "<ul><li><strong>open</strong></li></ul>")
        # Een sluittag voor een buitenste element sluit ook wat erin openstond.
        self.assertEqual(sanitize_credits_html("<p><em>schuin</p>"), "<p><em>schuin</em></p>")

    def test_text_and_attribute_values_are_escaped(self):
        sanitized = sanitize_credits_html('<p>&lt;script&gt;alert(1)&lt;/script&gt; &amp; "citaat"</p>')
        self.assertEqual(sanitized, "<p>&lt;script&gt;alert(1)&lt;/script&gt; &amp; &quot;citaat&quot;</p>")
        self.assertNotIn("<script>", sanitize_credits_html("&lt;script&gt; zonder tags"))

    def test_an_unknown_colour_gives_no_class(self):
        self.assertEqual(
            sanitize_credits_html('<span style="color: #000000">zwart</span><span color="rgb(23,50,77)">blauw</span>'),
            '<span>zwart</span><span class="rt-color-ink">blauw</span>',
        )
