Stackweight web design direction
================================

What the product is for
-----------------------

Stackweight is read by platform and security engineers who want two answers about the
stack their infrastructure code describes: what it costs each month, and which part gives way first as
load grows. The interface is a working instrument, not a marketing page. Every visual
choice below follows from that.

The idea: a structural drawing, in black and white
--------------------------------------------------

The name is about weight on a structure, so the visual language borrows from structural
and engineering drawings rather than from dashboard kits. The drawing is black ink on white
paper, with no accent colour.

- Ink on paper. Two themes with the same roles: light is near-black ink (#0a0a0a) on a
  warm-grey paper (#f6f6f5) with white sheets; dark is near-white ink (#f5f5f4) on black
  (#0a0a0a) with #111 sheets. Everything you can act on is ink: primary buttons, the focus
  ring, selection, links (underlined), the active tab and the selected segment.
- Colour means something or it is not used. Colour appears only for load bands, cost going
  up (red) or down (green), warnings (amber) and errors and destructive actions (red).
  Unknown or partial prices are amber with a dashed border. Everything else is grey.
- Section hatching carries load. Under 60 percent is a solid fill, 60 to 90 percent adds a
  single diagonal hatch, over 90 percent adds a cross-hatch. Every meter also prints its
  percentage and shows ticks at 60 and 90 percent, and a red tick past the end on overflow.
  So a band is always readable three ways (colour, pattern, number).
- Value-source badges stay grey; a glyph tells them apart: square for code, dot for
  variable, ring for default, triangle for usage, filled square for override. Only assumed
  (diamond) and hidden (dashed) take a muted amber.
- Drawing details stay quiet: 1 px hairlines, dimension lines with arrowheads and end ticks
  for ranges (a diamond marks the expected value), crop marks around the sign-in card, a
  title block in page footers, and a 16 px dot grid on canvases. The sign-in page shows an
  isometric section through a stack, each slab hatched by its load band.
- Depth stays subtle: sheets have a hairline border and a near-invisible shadow. Only
  floating things (dialogs, menus, the command palette, toasts) get a real shadow.

The one memorable thing is the hatch language on black and white. Everything around it
stays quiet.

Colour tokens (styles/tokens.css)
---------------------------------

Light / dark values. All text pairs are checked to WCAG 2.2 AA (4.5:1) and all control,
focus and chart-mark pairs to 3:1 by tests/unit/tokens.test.ts, in both themes; the same
test checks that the interactive tokens are neutral greys.

```text
paper        #f6f6f5 / #0a0a0a   page background
surface      #ffffff / #111111   sheets and panels
surface-2/3  #f9f9f8 #efefee / #151515 #1d1d1d   insets, table heads, tracks, hovers
canvas       #fbfbfa / #0c0c0c   diagram background with a dot grid
ink          #0a0a0a / #f5f5f4   text, primary button, focus, selection
ink-2, ink-3 secondary and muted text (ink-3 still passes 4.5:1 on every surface)
line, line-2 hairlines and control borders
line-strong  #848481 / #6e6e6c   3:1 rules, ticks and checkbox borders
band-low     #157a3c / #4fce7f   under 60 percent; also cost going down
band-mid     #9a5b00 / #f0b440   60 to 90 percent; also warnings
band-high    #c11f2b / #ff6b6b   over 90 percent; also errors and cost going up
*-weak       pale fills behind badges and notes of the same meaning
series-1..6  a grey ramp for chart series, told apart by order, line style and decals
code-*       the code surface: near-paper on light, near-black on dark
```

There is no accent colour: interactive elements are ink on paper in both themes.

Type
----

Two families, with clearly different jobs:

- Instrument Sans (variable, weight 400 to 700 and width 75 to 100 percent) for all
  interface text. Its width axis does real work: headings use 88 percent width and
  figures use 78 percent width with tabular numerals (.type-heading, .type-figure), so
  dense numeric readouts stay compact without a third typeface.
- IBM Plex Mono only for things that are literally code: resource addresses, variables,
  commands, keys, the definitions script and the "why" trace.

Scale in px: 11 micro and mono eyebrows, 12 caption, 13 controls and tables, 14 body,
15 card title, 19 section title, 26 page title, 30 readout, 40 hero readout, 54 sign-in
display. Body line height 1.45, headings 1.15. Sentence
case everywhere, no all-caps labels, prose kept under about 75 characters per line.

Space, radius, elevation
------------------------

- 4 px base spacing (space-1 to space-12).
- Radius by role, not one value for everything: chips 4, controls 7, diagram nodes 8,
  panels 12, sheets 16. Smaller things are sharper, like drawn parts.
- Sheets sit on the paper with a hairline border and a near-invisible shadow. Only things
  that float (dialogs, menus, the command palette, toasts, the drawer) get the float shadow.

Parts
-----

styles/parts.css holds the shared parts (buttons, inputs, segmented and underline tabs,
badges, source badges, meters, the range rule, tables, notes, menus, the title block and
crop marks). components/ui wraps them as React components. Dialogs, menus, tooltips and
toasts are Radix primitives in the shadcn/ui manner, styled with these tokens; the command
palette (Ctrl+K) uses cmdk. Radix's scroll lock adds a <style> element; the providers hand it
the page's CSP nonce so the policy still allows it.

The rack: what scales
---------------------

A part whose count can change is drawn as a rack, with a slot for each instance it may have. The same
rack is in the resource map, the load flow, the table, the inspector, deployments, environments and
comparisons (components/scaling, lib/scaling.ts, styles/scaling.css). There is no colour in it, but
red for what doesn't work.

- A slot is solid when its instance is ready, fills from the bottom while it starts, is hatched
  and empties while it leaves, dashed when it is wanted and has no machine to run on, crossed when
  it doesn't work, and an empty outline when there is room for it.
- A heavy line under the slots marks the fewest, a thin one with an end tick the most. Two bars close
  the rack when nothing more can come. Three dots leave it open when nothing limits it.
- Up to twelve slots stand for one instance each. After that a slot stands for 2, 5, 10, 20 and so on,
  and the text beside it says so. Two racks that are compared use the same size of slot.
- A solid tag with a triangle up says how many are added, an open one with a triangle down how many go.
- On a large rack the requests come in through a pipe with a tap over each ready slot, as wide as its share.
- The bar under a map is the time of the load: a solid mark up for each rise, an open one down for each fall.
  The arrow keys go from change to change, and all views show the same moment.
- Without motion a starting slot is half full and a leaving one hatched, so nothing is lost.

Motion
------

- GSAP drives interface motion (lib/motion.ts): dialogs and menus rise in, toasts slide up,
  page sections settle in order, meters fill. GSAP only ever animates from an offset back to
  the state CSS already set, so with motion off the page is simply in its final state.
- Durations: 120 ms for feedback, 180 to 280 ms for floating things, 240 ms for meters,
  320 ms for sheets. Ease-out (power3.out, cubic-bezier(0.2, 0.7, 0.2, 1)).
- One orchestrated moment: the slabs of the sign-in drawing settle in sequence. In the
  workspace, motion only answers actions: meters move to new values after an edit, and the
  previous result dims while a new evaluation computes, so the change is visible. Only slots that
  start or leave keep moving, because what they show is still going on.
- Diagram edges fade with stroke-opacity, never CSS opacity on SVG, which left trails when
  nodes were dragged in Chrome.
- prefers-reduced-motion turns GSAP off and cuts every CSS animation and transition to 1 ms.

Accessibility
-------------

- WCAG 2.2 AA contrast, enforced by a unit test on the token pairs.
- Visible 2 px ink focus ring with a 2 px gap on every interactive element, 3:1 or more
  in both themes.
- Bands use colour, hatch pattern and a printed percentage. Chart series use ECharts decal
  patterns and every chart has a visually hidden data table linked by aria-describedby.
- Faded diagram nodes (Bottlenecks lens) recede through a quieter frame and a muted
  meter, never through text opacity, so their names and figures keep AA contrast.
- The diagram is operable by keyboard: arrow keys move the selection between resources,
  Enter opens the inspector, Escape clears it, and the search box jumps to a resource.
- Tabs follow the WAI-ARIA pattern (arrow keys, Home, End). Dialogs, menus and the command
  palette trap focus and return it to the opener; the drawer is a native modal dialog.
- axe runs in the unit tests (structure, names, roles, ARIA) on the main screens and in the
  Playwright a11y spec (everything, contrast included) on every page in both themes.
- Benchmark method marks (square, survey mark, delta, diamond) always print the method name
  beside the shape.

Copy
----

Buttons start with a verb ("Create key", "Apply 2 fills"). No "please", no exclamation
marks. Errors say what happened and what to do next. Mock mode is labelled on every
screen ("Mock data") so fixture data is never mistaken for a server's.
