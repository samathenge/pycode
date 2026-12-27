<!-- Trimmed from Hallmark (MIT) and changed for pycode. See ../NOTICE.md. -->
# Controls, forms, motion, small screens

## States
Each control needs: default, hover, `:focus-visible`, active, disabled; and where it applies loading, error, success.
Focus rings appear at once. Hover changes one thing. Touch targets at least 44x44px.

## Forms
- A visible `<label>` for every field; placeholders are only examples.
- Errors next to the field, in words, saying how to fix it, linked with `aria-describedby`.
- Keep what was typed after an error. A form that sends nowhere yet must say so, not fake success.

## Motion
- About 120ms for press, 220ms for hover and menus, 420ms for panels; ease out on the way in.
- At most one entrance reveal per page. No parallax, custom cursors or endless loops.
```css
@media (prefers-reduced-motion: reduce) { *, *::before, *::after { animation: none !important; transition: none !important; } }
```
Never `transition: all`; never animate width, height, top or left.

## Small screens
- Start from one column; add columns at widths where the content needs them.
- `clamp()` for large type; `dvh` or `svh`, never `vh`, for full-height areas.
- Wide tables and code scroll inside their own box. `html, body { overflow-x: clip; }` is a guard, not the fix.

## Charts
Label axes and units, start bars at zero, label series directly, and give a text or table alternative.
