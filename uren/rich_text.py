import html
import re
from html.parser import HTMLParser
from urllib.parse import urlparse


ALLOWED_TAGS = {
    "p",
    "br",
    "strong",
    "b",
    "em",
    "i",
    "u",
    "h2",
    "h3",
    "ul",
    "ol",
    "li",
    "blockquote",
    "a",
    "span",
}
VOID_TAGS = {"br"}
SUPPRESSED_TAGS = {"script", "style", "iframe", "object", "embed"}
# Kleur via een vaste class in plaats van ``style="color: …"``. Zo kan de CSP
# ``style-src 'self'`` zonder ``'unsafe-inline'`` (FB-012), en krijgt elke kleur
# een eigen variant in het donkere thema. Eerder opgeslagen tekst met een
# style-attribuut wordt bij het tonen omgezet.
COLOR_CLASSES = {
    "#17324d": "rt-color-ink",
    "#bc4826": "rt-color-orange",
    "#247154": "rt-color-green",
    "#a33c39": "rt-color-red",
}
SAFE_COLORS = set(COLOR_CLASSES)
CLASS_COLORS = {value: key for key, value in COLOR_CLASSES.items()}
RGB_COLORS = {
    "rgb(23, 50, 77)": "#17324d",
    "rgb(188, 72, 38)": "#bc4826",
    "rgb(36, 113, 84)": "#247154",
    "rgb(163, 60, 57)": "#a33c39",
}
RGB_PATTERN = re.compile(
    r"^rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)$",
    re.IGNORECASE,
)
COLOR_PATTERN = re.compile(r"^\s*color\s*:\s*(#[0-9a-fA-F]{6})\s*;?\s*$")
RICH_TAG_PATTERN = re.compile(
    r"<\s*/?\s*(?:div|p|br|strong|b|em|i|u|h2|h3|ul|ol|li|blockquote|a|span|font)\b",
    re.IGNORECASE,
)


def _safe_href(value):
    parsed = urlparse(value.strip())
    if parsed.scheme.lower() in {"http", "https", "mailto"}:
        return value.strip()
    return ""


class _SafeRichTextParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.output = []
        self.stack = []
        self.suppressed_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if self.suppressed_depth:
            if tag in SUPPRESSED_TAGS:
                self.suppressed_depth += 1
            return
        if tag in SUPPRESSED_TAGS:
            self.suppressed_depth = 1
            return

        output_tag = "span" if tag == "font" else ("p" if tag == "div" else tag)
        if output_tag not in ALLOWED_TAGS:
            return

        safe_attrs = []
        attrs = dict(attrs)
        if output_tag == "a":
            href = _safe_href(attrs.get("href", ""))
            if href:
                safe_attrs.extend((("href", href), ("rel", "noopener noreferrer")))
        elif output_tag == "span":
            color = attrs.get("color") or ""
            style_match = COLOR_PATTERN.fullmatch(attrs.get("style") or "")
            if style_match:
                color = style_match.group(1)
            for name in (attrs.get("class") or "").split():
                if name in CLASS_COLORS:
                    color = CLASS_COLORS[name]
            color = color.lower()
            rgb_match = RGB_PATTERN.fullmatch(color)
            if rgb_match:
                color = f"rgb({', '.join(rgb_match.groups())})"
            color = RGB_COLORS.get(color, color)
            if color in SAFE_COLORS:
                safe_attrs.append(("class", COLOR_CLASSES[color]))

        serialized_attrs = "".join(
            f' {name}="{html.escape(value, quote=True)}"'
            for name, value in safe_attrs
        )
        self.output.append(f"<{output_tag}{serialized_attrs}>")
        if output_tag not in VOID_TAGS:
            self.stack.append(output_tag)

    def handle_startendtag(self, tag, attrs):
        raw_tag = tag.lower()
        if raw_tag in SUPPRESSED_TAGS:
            return
        output_tag = (
            "span" if raw_tag == "font" else ("p" if raw_tag == "div" else raw_tag)
        )
        if output_tag not in ALLOWED_TAGS:
            return
        self.handle_starttag(tag, attrs)
        if (
            output_tag not in VOID_TAGS
            and self.stack
            and self.stack[-1] == output_tag
        ):
            self.output.append(f"</{self.stack.pop()}>")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.suppressed_depth:
            if tag in SUPPRESSED_TAGS:
                self.suppressed_depth -= 1
            return
        output_tag = "span" if tag == "font" else ("p" if tag == "div" else tag)
        if output_tag not in self.stack:
            return
        while self.stack:
            current = self.stack.pop()
            self.output.append(f"</{current}>")
            if current == output_tag:
                break

    def handle_data(self, data):
        if not self.suppressed_depth:
            self.output.append(html.escape(data))

    def finish(self):
        while self.stack:
            self.output.append(f"</{self.stack.pop()}>")
        return "".join(self.output)


def _plain_text_to_html(content):
    paragraphs = []
    for block in re.split(r"\n\s*\n", content.strip()):
        if not block:
            continue
        paragraphs.append(f"<p>{html.escape(block).replace(chr(10), '<br>')}</p>")
    return "".join(paragraphs)


def sanitize_credits_html(content):
    content = content or ""
    if not RICH_TAG_PATTERN.search(content):
        return _plain_text_to_html(content)
    parser = _SafeRichTextParser()
    parser.feed(content)
    parser.close()
    return parser.finish()
