---
name: hallmark
description: Visual design of web pages and UI (HTML/CSS). Not back-end code.
license: MIT (see LICENSE.txt)
changes: Heavily trimmed from Hallmark and rewritten for pycode (see NOTICE.md)
---
# Hallmark: web and UI design

For how a web page or interface looks. Not for back-end code, scripts, documents or slide decks.

## Before writing
1. Look for an existing design: `DESIGN.md`, tokens or `:root` variables, Tailwind config, component library, fonts. If there
   is one, follow it; do not restyle what you were not asked to change.
2. Know the audience, the one action the page should lead to, the tone, and what real material exists (text, numbers,
   pictures, logos). Infer what you can and state it in one line; ask only if the answer would change the page.
3. For a new design, choose a direction before coding: layout shape, two fonts at most, paper, ink and one accent colour,
   and one memorable element made from the real material. Read `references/design.md`.

## Always
- Colours and fonts are variables declared once in `:root`.
- Never invent numbers, quotes, testimonials, customers or logos. Leave them out or mark a clear placeholder.
- Works at 320 px wide with no sideways scrolling.
- Text contrast at least 4.5:1. Every control has a visible `:focus-visible` style and a text label.
- Animate only `transform` and `opacity`; honour `prefers-reduced-motion`; content shows without JavaScript.
- Use what the project already has. Do not add CDN links, web fonts or packages unless the user agrees.

## Avoid these generated-looking defaults
Purple-to-blue gradients, gradient text, glowing blobs; three identical icon cards; cards inside cards; emoji as icons;
small tracked capitals above every heading; one coloured or italic word in a headline; "seamless", "powerful",
"revolutionise"; fake browser or app screenshots drawn in CSS.

For forms, controls and motion, read `references/states.md`. Before handing over, go through `references/checklist.md`.

You cannot see the page from its source. Say what you checked and what needs a look in a browser.
