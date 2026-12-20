Stackweight web design direction
================================

What the product is for
-----------------------
Stackweight is read by platform and security engineers who want two answers about a
Terraform or Ansible stack: what it costs each month, and which part gives way first as
load grows. The interface is a working instrument, not a marketing page. Every visual
choice below follows from that.

The idea: a structural drawing of a stack
-----------------------------------------
The name is about weight on a structure, so the visual language borrows from structural
and engineering drawings rather than from dashboard kits.

- Drafting film and ink. Light theme surfaces are a cool grey-blue film (paper #eef1f4)
  with white sheets on top; text is a blue-black drafting ink (#14212e), never pure black.
  The dark theme is the same drawing at night: deep blue ink paper (#0c1520), not a
  neutral black.
- Section hatching carries load. On engineering drawings, hatching tells materials apart.
  Here it tells load bands apart: under 60 percent is a solid fill, 60 to 90 percent adds a
  single diagonal hatch, over 90 percent adds a cross-hatch. Every meter also prints its
  percentage. So a band is always readable three ways (colour, pattern, number), which is
  how the "colour is never the only signal" requirement is met everywhere: node meters,
  inspector tables, the legend, the sign-in drawing and the chart decals.
- Gauge readouts. The top bar of the workspace reads like a row of instruments: the monthly
  total with its range drawn as a dimension line (low and high ticks, expected value
  marked), the coverage ring, and the first bottleneck with its hatch swatch.
- The canvas is a drafting table: a quiet dot grid, groups drawn as thin labelled frames
  that nest provider, region, network, zone and subnet, and security groups as dashed
  hulls, like a boundary marked on a plan.

The one memorable thing is the hatch language. Everything around it stays quiet.

Colour tokens (styles/tokens.css)
---------------------------------
Light / dark values. All text pairs are checked to WCAG 2.2 AA (4.5:1) and all control,
focus and chart-mark pairs to 3:1 by tests/unit/tokens.test.ts, in both themes.

  paper        #eef1f4 / #0c1520   page background
  surface      #ffffff / #131e2b   sheets and panels
  surface-2/3  insets and hovers
  canvas       #f4f6f8 / #0f1925   diagram background with a dot grid
  ink          #14212e / #e8eef5   primary text
  ink-2, ink-3 secondary and muted text (ink-3 still passes 4.5:1 on every surface)
  line         hairlines (decorative only)
  line-strong  control borders (3:1 against surfaces)
  accent       #2f44d0 / #95a3ff   ultramarine: the only interactive colour (links,
               primary buttons, selection, focus ring)
  band-low     #0e7552 / #4cd6a0   under 60 percent
  band-mid     #935700 / #f2b648   60 to 90 percent (boundaries inclusive)
  band-high    #be1d34 / #ff7b8c   over 90 percent
  src-*        one colour per value source (code, variable, default, assumed, hidden,
               usage, override, unknown); badges always print the source name too
  series-1..6  categorical colours for drivers, actions and chart series, chosen to stay
               apart from the band colours
  code-*       a dark code surface used in both themes for commands, scripts and traces

Why ultramarine: the band colours already use green, amber and red, so the interactive
colour must not look like a band. A saturated blue reads as "you can act on this" and
stays clear of all three.

Type
----
Two families, with clearly different jobs:

- Instrument Sans (variable, weight 400 to 700 and width 75 to 100 percent) for all
  interface text. Its width axis does real work: headings use 88 percent width and
  figures use 78 percent width with tabular numerals (.type-heading, .type-figure), so
  dense numeric readouts stay compact without a third typeface.
- IBM Plex Mono only for things that are literally code: resource addresses, variables,
  commands, keys, the definitions script and the "why" trace.

Scale (rem at 16 px), after the classic typographic scale: 11 micro, 12 caption, 14 body,
16 lead, 18 h3, 21 h2, 24 h1, 36 display. Body line height 1.45, headings 1.15. Sentence
case everywhere, no all-caps labels, prose kept under about 75 characters per line.

Space, radius, elevation
------------------------
- 4 px base spacing (space-1 to space-12).
- Radius by role, not one value for everything: chips 3, controls 6, diagram nodes 7,
  panels 10, sheets 14. Smaller things are sharper, like drawn parts.
- No drop shadows on panels; sheets sit on the paper with a hairline border. Only things
  that float (drawer, tooltips, the dragged node) get the float shadow.

Motion
------
- Durations: 120 ms for feedback, 240 ms for meters filling, 320 ms for sheets.
- Ease-out curve cubic-bezier(0.2, 0.7, 0.2, 1).
- One orchestrated moment: the slabs of the sign-in drawing settle in sequence. In the
  workspace, motion only answers actions: meters move to new values after an edit, and the
  previous result dims while a new evaluation computes, so the change is visible.
- prefers-reduced-motion cuts every animation and transition to 1 ms.

Accessibility
-------------
- WCAG 2.2 AA contrast, enforced by a unit test on the token pairs.
- Visible 2 px focus ring in the accent colour on every interactive element.
- Bands use colour, hatch pattern and a printed percentage. Chart series use ECharts decal
  patterns and every chart has a visually hidden data table linked by aria-describedby.
- Faded diagram nodes (Bottlenecks lens) recede through a quieter frame and a muted
  meter, never through text opacity, so their names and figures keep AA contrast.
- The diagram is operable by keyboard: arrow keys move the selection between resources,
  Enter opens the inspector, Escape clears it, and the search box jumps to a resource.
- Tabs follow the WAI-ARIA pattern (arrow keys, Home, End); the drawer is a native modal
  dialog, so focus is trapped and returns to the opener.
- axe runs in the unit tests (structure, names, roles, ARIA) on the main screens and in the
  Playwright a11y spec (everything, contrast included) on every page in both themes.
- Benchmark method marks (square, survey mark, delta, diamond) always print the method name
  beside the shape.

Copy
----
Buttons start with a verb ("Create key", "Apply 2 fills"). No "please", no exclamation
marks. Errors say what happened and what to do next. Mock mode is labelled on every
screen ("Mock data") because the server is not wired to the web app yet.
