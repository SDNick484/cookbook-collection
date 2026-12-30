---
name: Cookbook Collection
description: A family's cookbooks as a quiet, tactile shelf. Find the dish, then take down the book.
colors:
  paper: "#f4efe6"
  card: "#fbf8f2"
  ink: "#2a2520"
  ink-soft: "#4f473f"
  ink-hover: "#3b3631"
  muted: "#675e54"
  line: "#e2d9ca"
  chip: "#ece4d6"
  well: "#f0eadf"
  page-rust: "#a2412b"
  page-rust-tint: "#f1e4dc"
  recipe-green: "#3d6b45"
  recipe-green-tint: "#e2e6dc"
  away-amber: "#865a0e"
  away-amber-tint: "#ece3d4"
  ground-dark: "#11100e"
  paper-dark: "#1c1a17"
  card-dark: "#26231f"
  ink-dark: "#ece6dc"
  ink-soft-dark: "#c3baae"
  muted-dark: "#a79d90"
  line-dark: "#3a352f"
  chip-dark: "#332f29"
  well-dark: "#2d2924"
  page-rust-dark: "#e0805f"
  recipe-green-dark: "#8fc79a"
  away-amber-dark: "#e2b55a"
typography:
  recipe-title:
    fontFamily: "Iowan Old Style, Palatino Linotype, Palatino, Book Antiqua, Georgia, serif"
    fontSize: "40px"
    fontWeight: 500
    lineHeight: "46px"
    letterSpacing: "-0.01em"
  book-title:
    fontFamily: "Iowan Old Style, Palatino Linotype, Palatino, Book Antiqua, Georgia, serif"
    fontSize: "34px"
    fontWeight: 500
    lineHeight: "40px"
    letterSpacing: "-0.01em"
  headline:
    fontFamily: "Iowan Old Style, Palatino Linotype, Palatino, Book Antiqua, Georgia, serif"
    fontSize: "32px"
    fontWeight: 500
    lineHeight: 1.25
  idea-title:
    fontFamily: "Iowan Old Style, Palatino Linotype, Palatino, Book Antiqua, Georgia, serif"
    fontSize: "24px"
    fontWeight: 500
    lineHeight: "29px"
  title:
    fontFamily: "Iowan Old Style, Palatino Linotype, Palatino, Book Antiqua, Georgia, serif"
    fontSize: "22px"
    fontWeight: 500
    lineHeight: 1.25
  card-title:
    fontFamily: "Iowan Old Style, Palatino Linotype, Palatino, Book Antiqua, Georgia, serif"
    fontSize: "17px"
    fontWeight: 500
    lineHeight: "21px"
  step:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "23px"
    fontWeight: 500
    lineHeight: "33px"
  ingredient:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "22px"
    fontWeight: 500
    lineHeight: "28px"
  recipe-row:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "16px"
    fontWeight: 500
    lineHeight: "22px"
  body:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "14px"
    fontWeight: 500
    lineHeight: 1.45
  body-touch:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "15px"
    fontWeight: 500
    lineHeight: 1.45
  label:
    fontFamily: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "13px"
    fontWeight: 500
    lineHeight: 1.45
rounded:
  cover: "3px"
  control: "6px"
  surface: "8px"
  bubble: "12px"
  sheet: "14px"
  pill: "99px"
spacing:
  page-inset: "8px"
  control-gap: "8px"
  card-pad: "16px"
  gutter-phone: "16px"
  gutter-tablet: "20px"
  gutter-desktop: "28px"
components:
  button:
    backgroundColor: "{colors.card}"
    textColor: "{colors.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.control}"
    padding: "0 14px"
    height: "36px"
  button-primary:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.card}"
    typography: "{typography.body}"
    rounded: "{rounded.control}"
    padding: "0 14px"
    height: "36px"
  button-primary-hover:
    backgroundColor: "{colors.ink-hover}"
    textColor: "{colors.card}"
  button-touch:
    typography: "{typography.body-touch}"
    height: "44px"
  chip:
    backgroundColor: "{colors.card}"
    textColor: "{colors.ink}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    padding: "0 11px"
    height: "28px"
  page-badge:
    backgroundColor: "{colors.page-rust-tint}"
    textColor: "{colors.page-rust}"
    rounded: "{rounded.pill}"
    padding: "0 11px"
    height: "28px"
  recipe-badge:
    backgroundColor: "{colors.recipe-green-tint}"
    textColor: "{colors.recipe-green}"
    rounded: "{rounded.pill}"
    padding: "0 11px"
    height: "28px"
  away-badge:
    backgroundColor: "{colors.away-amber-tint}"
    textColor: "{colors.away-amber}"
    rounded: "{rounded.pill}"
    padding: "0 8px"
    height: "22px"
  search:
    backgroundColor: "{colors.well}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "7px 12px 7px 42px"
    height: "48px"
  nav-item-active:
    backgroundColor: "{colors.chip}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0 9px"
    height: "36px"
  idea-card:
    backgroundColor: "{colors.card}"
    textColor: "{colors.ink}"
    typography: "{typography.idea-title}"
    rounded: "{rounded.surface}"
    padding: "{spacing.card-pad}"
  cover-well:
    backgroundColor: "{colors.well}"
    rounded: "{rounded.surface}"
    padding: "18px 22%"
  step-timer:
    backgroundColor: "{colors.card}"
    textColor: "{colors.ink}"
    rounded: "{rounded.pill}"
    padding: "0 20px 0 17px"
    height: "56px"
---

# Design System: Cookbook Collection

## Overview

**Creative North Star: "The Kitchen Bookshelf"**

On the shelf, the books are the pictures. Their covers stand upright in shallow wells, lit just enough to look like objects, and everything around them is the shelf: warm, plain, and quiet. A rail on the left holds what you have. A raised page on the right holds the answer. The interface has done its work when someone reaches for the book.

The feel is tactile without imitating anything. Controls are thin raised planes that you press, fields are recesses that you fill, and selected things turn to ink. Depth comes from tone, a hairline edge, and a short shadow. Nothing pretends to be wood, leather, or a turning page.

Type grows with distance. A catalog row is read in the hand, a suggestion on the Cook page from across the kitchen, and a recipe step from the stove, so each is larger than the last. Light and dark are the same room at different hours: the planes keep their order and the colors keep their meaning.

One page is different on purpose. Photos ("What we've cooked") is the family's own food, and there the dishes lead. It may look and feel like a food blog.

Everywhere, the design rejects the generic admin dashboard, fake wood and leather, and the glossy app store. Outside Photos, it rejects the food blog too.

**Key Characteristics:**
- Warm paper tones with ink for every selected state and main action.
- Three signal colors, each with one meaning as a badge.
- Serif for names of books and dishes, system sans for everything you operate.
- One text weight, with hierarchy from size, face, and tone.
- Raised controls, recessed fields, hairline dividers, short shadows.
- Covers are the imagery on the shelf, and the family's own food photos lead on the Photos page. There is no stock photography.

## Colors

Warm, low-chroma paper and ink, with rust, green, and amber kept for meaning. The base colors are CSS custom properties at the top of `static/style.css`. Wells, tints, and hairlines are mixed from them with `color-mix()`, so change a base color and not a mix. The hex values given here for mixes are what they resolve to.

### Primary
- **Page Rust** (#a2412b light, #e0805f dark, `--accent`): the page number in a printed book, on its tint. It also colors the leaf in the brand mark, error text, and the label of a destructive action.

### Secondary
- **Recipe Green** (#3d6b45 light, #8fc79a dark, `--ok`): a full recipe of the family's own, on its tint. It also marks success and good news, such as a finished import or a price that reached its target.

### Tertiary
- **Away Amber** (#865a0e light, #e2b55a dark, `--warn`): a book that is off its shelf, on its tint. It also marks something to check, such as an uncertain page number.

### Neutral
- **Shelf Paper** (#f4efe6 light, #1c1a17 dark, `--paper`): the ground behind everything in light. In dark the ground is darker still (#11100e) and this becomes the page.
- **Page Card** (#fbf8f2 light, #26231f dark, `--card`): raised surfaces, controls, and in light the page itself.
- **Ink** (#2a2520 light, #ece6dc dark, `--ink`): main text, primary buttons, and every "on" state: the current step, a ticked ingredient, a chosen mode, a lit star.
- **Soft Ink** (#4f473f light, #c3baae dark, `--soft`): authors, summaries, and labels of things not selected.
- **Muted Ink** (#675e54 light, #a79d90 dark, `--muted`): counts, captions, placeholders, icons, and the focus ring.
- **Well** (#f0eadf light, #2d2924 dark, `--well`): fields, segmented tracks, and the recess a cover stands in.
- **Chip Linen** (#ece4d6 light, #332f29 dark, `--chip`): focused fields, the current rail item, and image placeholders.
- **Ruled Line** (#e2d9ca light, #3a352f dark, `--line`): the base that hairlines are mixed from.

### Named Rules
**The Three Badges Rule.** Rust is a page in a printed book, green is a full recipe of ours, amber is a book off its shelf. A tinted pill in one of these colors means exactly that, and no other badge may borrow them.

**The Ink Means On Rule.** Selection and the main action are ink, never a signal color. If a control turns rust, green, or amber when chosen, it is wrong.

**The Measured Pair Rule.** Every text color meets WCAG AA (4.5:1) on every surface it sits on, in both themes. The tightest pair today is amber on its tint at 4.74:1. Measure a new pair before using it.

## Typography

**Display Font:** Iowan Old Style (with Palatino Linotype, Palatino, Book Antiqua, Georgia)
**Body Font:** the system sans (system-ui, with Segoe UI and Roboto)

**Character:** a bookish old-style serif names things, and the device's own sans operates them. No web fonts are loaded, so the serif varies by device. Layouts must hold with any font in the stack.

### Hierarchy
- **Recipe title** (500, 40px/46px, -0.01em; 32px/38px on phones): the name at the top of a recipe page, up to 24 characters a line. Long names step down to 30px/37px.
- **Book title** (500, 34px/40px, -0.01em; 26px/31px on phones): the name at the top of a book page.
- **Headline** (500, 32px, 1.25; 26px on phones): page headings such as "What should we cook?"
- **Idea title** (500, 24px/29px; 26px/32px on the kitchen tablet): a suggested dish on the Cook page.
- **Title** (500, 22px, 1.25): section headings.
- **Card title** (500, 17px/21px; 15px/19px on phones): a book in the catalog grid. Titles wrap in full and are never cut off.
- **Step** (500, 23px/33px, sans) and **Ingredient** (500, 22px/28px, sans): read from the stove. On phones they are 21px/30px and 20px/27px.
- **Recipe row** (500, 16px/22px, sans): a recipe name in an index.
- **Body** (500, 14px, 1.45; 15px on touch screens and below 1200px): controls and text. Descriptions stop at 62 to 66 characters a line.
- **Label** (500, 13px, 1.45; 14px on touch screens and below 1200px): counts, bylines, and captions.

### Named Rules
**The One Weight Rule.** Text is weight 500. Size, face, and tone carry the hierarchy. 600 is only for emphasis inside a sentence (`strong`), and 700 is never used.

**The Names in Serif Rule.** Serif is for headings and the names of books, suggested dishes, and dishes on the Photos page. Buttons, fields, badges, rows, and steps are sans.

**The Steady Numbers Rule.** Pages, counts, quantities, and timers use tabular figures, so columns line up and a running timer doesn't shift.

## Layout

A fixed rail and a flexible page. From 1200px the rail is 292px wide, full height, and sticky. The page fills the rest, inset 8px from the window, with its content capped at 1200px and 28px gutters. The recipe page has no rail at any size: a 56px top bar and up to 1320px of width, with ingredients in a 400px sticky column beside the steps.

There are two main breakpoints, and one DOM serves all of them:
- **Kitchen tablet** (below 1200px): the rail narrows to 244px and gutters to 20px. Controls grow to 44px, as they do on any touch screen. Cook suggestions become one column with larger titles.
- **Phone** (below 768px): the rail becomes a 56px sticky top bar, the page goes edge to edge with 16px gutters, menus become bottom sheets, and filters scroll sideways in one line. The Cook page keeps cuisine and Shuffle fixed at the bottom, and the recipe page keeps its Ingredients and Steps switch there, within reach of a thumb.

The catalog grid fills with cards at least 164px wide (24px row gap, 16px column gap), four across on the tablet in landscape and three in portrait. On the phone they are at least 100px wide, three across. Every book is on the page: below 1200px a row of letter ranges at the bottom of the screen jumps through a long list. Recipe rows are a fixed badge column (78px, 72px on the tablet, 74px on the phone) followed by the name, so page numbers form one straight edge to scan. Search results group rows by book, with the cover and title at left and the matching recipes at right. Recipes named for the search come first, and the rest follow under "Other matches".

**The Badge Column Rule.** In any list of recipes, where to find it comes first and lines up down the list.

## Elevation & Depth

Three levels, told apart by tone first and a short shadow second. The **ground** is lowest. The **page** sits on it with a hairline edge. **Raised** things (cards, controls, the index) sit on the page. Wells have no edge and no shadow, and in light they are a step darker than their surface. In dark the ground is darkest and every level above it is lighter, wells included, so the edge does most of the work of telling them apart.

### Shadow Vocabulary
The variables in `static/style.css` are the source. Edges and drops are mixed from ink in light and from the line color and black in dark.
- **Button** (`--sh-btn`, `0 1px 2px 0 var(--drop), 0 0 0 1px var(--edge)`): buttons, chips, filters, and the selected part of a segmented control.
- **Card** (`--sh-card`, `0 0 0 1px var(--edge), 0 1px 2px 0 var(--drop), 0 3px 4px -2px var(--drop2)`): the index, idea cards, notes, and panels.
- **Badge** (`--sh-badge`): the same edge and drop, mixed from the badge's own text color.
- **Page** (`--sh-panel`, `0 0 0 .5px var(--hair), 0 1px 2px 0 var(--drop2)`): the page and the steps column.
- **Over** (`--sh-over`, `0 0 0 1px var(--edge), 0 1px 2px 0 var(--drop), 0 6px 8px -4px var(--drop)`): menus, dialogs, Ask, and docked timers.

### Named Rules
**The Short Shadow Rule.** A shadow reaches no more than 8px of blur, always with an edge. If a surface needs more to stand out, its tone is wrong.

**The Press Rule.** Buttons go down when pressed (`scale(.97)`, 150ms). They do not lift on hover; hover only changes tone, and only on devices with a fine pointer.

### Motion
Motion confirms an action and never decorates. One curve, `cubic-bezier(.23, 1, .32, 1)`, starts fast and settles without overshoot. Tone and press take 150ms, menus 150ms, and dialogs and Ask 240ms. With reduced motion on, animations are off and transitions are instant.

## Shapes

Corners get rounder as things get easier to pick up. Covers are nearly square, like real books (3px). Buttons, fields, and photos are gently eased (6px). Cards, the page, wells, and dialogs are 8px. Speech and notices use 12px, and bottom sheets 14px on their top corners. Anything that is a value or a choice is a full pill (99px): badges, chips, filters, segmented controls, back links, and timers.

Dividers are hairlines (.5px) inside a surface, inset 14px between rows. Surfaces are outlined by the 1px edge in their shadow, not by a border. Icons are line drawings on a 24px grid at 16px, with a 2.2 stroke and round ends, in muted ink. An icon is filled only when its flag is on, as with ★ and ♥.

## Components

### Buttons
Thin planes that you press.
- **Shape:** gently eased (6px), 36px high with 14px side padding. 44px high on touch screens and below 1200px, and 48 to 56px on the Cook and recipe pages.
- **Default:** card color, ink text, button shadow, muted icon.
- **Primary:** solid ink with paper-toned text and no shadow. One per surface, such as Shuffle on the Cook page.
- **Destructive:** a default button with a rust label. It is never filled.
- **Link button:** soft ink, underlined with a .5px line, no plane.
- **States:** hover shifts tone slightly, press scales to .97, disabled drops to 55% opacity. Focus is a 2px muted ring, 2px outside, the same on every control.

### Chips and filters
Small pills in the card color with the button shadow (28px high, 44px when tappable on touch screens). A filter pill shows its name in soft ink and its chosen value in ink, and opens the device's own picker.

### Badges
Signature pieces: they say where a dish is.
- **Page badge:** rust on its tint, 16px tabular figures, 28px high. On the Cook page it is 20px type and 34px high, to be read from a distance.
- **Recipe badge:** green on its tint, for a full recipe of the family's own.
- **Web badge:** neutral card color, for a recipe on a website.
- **Away badge:** amber on its tint, 22px high, for a book off its shelf.

### Cards and surfaces
- **Catalog card:** a cover standing in a well, whole and in its own shape, with its foot on the same line as its neighbors. Title and author are on the page below. The well darkens on hover. The card itself has no box.
- **Idea card:** a suggested dish. A raised surface with 16px padding: the name in serif, then badge and book, then why it was suggested.
- **Index:** one raised surface holding all results, divided by hairlines. Rows are not separate cards.
- **Cover without an image:** one of ten deep, fixed cloth colors chosen from the title, with a fine spine line and cream type. House recipes are always green (#3d6b45).

### Inputs
Recessed fields: well color, no border, 6px corners, 15px type. The field deepens on focus and shows the same ring as every control. Selects are raised, since they are pressed and not typed in. The catalog search is 48px high with 17px type.

### Navigation
The rail lists places in two columns with line icons, in soft ink. The current place is ink on a recessed plane, with no colored marker. Below it, ingredients with their recipe counts answer "What do you have?" On phones, navigation opens from the top bar as a bottom sheet with 52px rows.

### Segmented control
A recessed pill track with one raised pill inside. Under the catalog on phones and tablets it holds the letter ranges (such as A to B, then C to E), as many as fit at 44px each, and the raised one is where you are. On the Cook page the same control becomes a radio list on the rail and a line of pills on the phone, where the chosen pill is ink.

### Ten stars
One slider with ten cells, tapped or dragged, in half steps. Filled stars are ink and empty ones are faint. An average of past cookings is drawn in muted ink, so it never looks like a rating the family set.

### Recipe steps
The current step is a raised card with an ink number. Finished steps sink into a well with a check and a strike. Timers are 56px pills that turn to ink while running and dock at the bottom of the screen.

### Photos page
"What we've cooked": the one place where food photography leads. It shows one day at a time, newest first.
- **The day:** a very large photo in its own shape, never cropped, up to nearly the height of the window, so the day before shows at the fold. From 1000px the words sit in a 384px column at the right (280px on the kitchen tablet). Below that they go under the photo, and on phones the photo runs edge to edge.
- **The words:** the date in muted serif, the dish as the heading (500, 34px/40px serif; 28px/34px below 1200px), then its book in sans with the page badge. Dishes of the same day follow each other under one date, at 24px/29px.
- **A named day:** the name takes the heading, with the date under it. It is rare, and an ordinary day shows no empty place for one. Editors tap the date to write it, in place.
- **The strip:** 44 by 58px photos of every day, grouped by year, with an ink ring on the current one. It holds the bottom of the words column, and the bottom of the screen on smaller sizes. With more than a dozen days, a year pill joins it.

It uses the app's colors and type, uses only photos the family took, and keeps the book and page with every dish.

**The Photos Page Rule.** Food photography may lead on the Photos page and nowhere else. On other pages a dish photo is a small supporting picture beside the recipe or book it belongs to.

### Menus, dialogs, and Ask
Row and book actions open in a popover beside their button, and as a bottom sheet on phones. Dialogs are for forms and choices that can't happen in place. Ask is a 460px panel beside the page, so an answer stays while you look at a book.

## Do's and Don'ts

### Do:
- **Do** let the covers carry the color on the shelf. Keep everything around them paper, ink, and well.
- **Do** let the food lead on the Photos page, with one large photo at a time in its own shape.
- **Do** put where to find a dish (page, book, shelf) beside its name wherever a dish appears.
- **Do** save frequent actions on the tap, in the row, with no dialog.
- **Do** use ink for the one main action on a surface and for every selected state.
- **Do** build from the variables in `static/style.css`, and check both themes.
- **Do** meet WCAG 2.2 AA, and make every control at least 44 by 44px on phones and touch screens.
- **Do** let long titles and names wrap in full in the catalog.
- **Do** design for missing data: no page, no photo, no rating, no shelf.

### Don't:
- **Don't** let the food blog look spread past the Photos page: elsewhere, no large food photography, long introductions, or script fonts competing with the covers.
- **Don't** make it a generic admin dashboard: no cold greys, no blue accent, and no stat tiles leading a page.
- **Don't** fake wood, leather, page curls, or stitching. The tactile feel stays in planes, edges, and short shadows.
- **Don't** go glossy: no decorative gradients, glass blur, glowing shadows, or bouncy motion.
- **Don't** use rust, green, or amber for decoration, or put anything else in a tinted pill of those colors.
- **Don't** use weight for hierarchy, or load a web font to get it.
- **Don't** write a `prefers-color-scheme` rule. `data-theme` on `<html>` is the only switch.
