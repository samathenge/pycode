<!-- Trimmed from Hallmark (MIT) and changed for pycode. See ../NOTICE.md. -->
# Design direction

## Shape
Pick what fits the content, not hero, three cards, call to action, footer by habit. Options: a long reading column; a
catalogue or index list; one large picture or product with little else; a split of argument and working example; a sequence
of real steps; a dense workbench for a tool people use. On the first screen (1280x800) show the headline, one sentence and
the main action.

## Type
- At most a display face and a body face. Without web fonts, use a considered system stack.
- Body 16px or more, line height 1.5-1.65, line length 45-75 characters.
- Display headings: line height 1.0-1.15, slightly tight tracking, `text-wrap: balance`.
- Two or three weights with clear contrast. Sentence case for labels.

## Colour
- `oklch()` for tokens. Tint paper and greys slightly toward the accent's hue; avoid pure black and white surfaces.
- One accent, used on little area: the main action, links, focus, the key data series.
- Red and green never as the only signal. Dark mode only if asked, designed rather than inverted.

## Space and surfaces
- One spacing scale (4, 8, 12, 16, 24, 40, 64, 96px) as variables; `gap` between siblings.
- Separate with space first, then a hairline, then a tint, then a card. A card has a border or a shadow, not both.
- Cap the content width and centre it. Vary section spacing and composition.
- Image grid tracks: `minmax(0, 1fr)`. Headings: `overflow-wrap: break-word; min-width: 0`.

## Words
Use the subject's own nouns and facts. A headline that would fit any competitor is too vague. Short headings that say what
the reader will find.
