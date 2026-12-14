---
name: palette
description: Explore, edit, and compare color palettes on a representative sample of the user's work, then export the chosen colors. Use for hands-on recoloring of interfaces, brand materials, slides, print layouts, illustrations, and other visual designs.
---

# Palette

Make a local color explorer using [the standalone HTML template](assets/palette.html). Put the user's work in the preview and keep the editor, original-palette comparison, and downloads from the template.

1. **Find the visual source.** Read supplied artifacts and the relevant project colors, components, or layouts. Start with the current colors where available. Keep requested brand colors and preserve the work's layout, type, content, and imagery. If no artifact exists, make a representative sample for the intended use and label it as a mockup. Add candidate palettes only when they help answer the brief.
2. **Build a representative preview.** Show the colors in use, including foregrounds, backgrounds, accents, and meaningful states. For UI, inventory the components in the requested surface from the source and existing previews. Put them in one browsable page with a realistic assembled example and the color-relevant variants and states. Reuse the project's components or their actual rendered markup and styles whenever possible. List any approximations or gaps. For a brand, slide, print layout, or illustration, use the pieces that matter for that design. Reference photos can inform the palette and stay intact while editable artwork and layout colors change.
3. **Wire the sample to the editor.** Copy the template to a fresh local HTML file. Replace the sample markup, scoped CSS, and JSON in `#palette-data`. Escape literal `<` in the serialized data as `\u003c` before embedding it. Scope sample styles to `#palette-preview` and embed the assets. Keep the template's local editor scripts and use fixture data and preview-only interactions for product screens. Localize controls and labels for the intended reader.
4. **Verify and hand off.** Open the result in a browser, edit a color used by multiple elements, switch to the original and back, and download the draft. For relevant text and controls, configure explicit contrast checks for the actual color pairs. Examine image, gradient, or composited backgrounds in context. Return the local file and explain any coverage or fidelity gaps. Treat exported CSS or JSON as a draft for applying in the source.

## Template data

- `colors` is an array of `{ "name": "--canvas", "label": "Canvas", "value": "#F4F0E8" }` entries. Preserve the project's original names. Names without a CSS prefix map to variables such as `--canvas`. When a name is reused across source selectors or themes, qualify it with that context and set `property` to a distinct preview CSS variable. Use concrete CSS color values.
- `presets` is optional. Each `{ "label": "Cool paper", "colors": { "--canvas": "#E9EFF4" } }` overrides some of the original values by name.
- `checks` is optional. Each check has `label`, `foreground`, `background` (color names), and `minimum` (the target ratio). Use 4.5 for normal web text and 3 for large text or applicable non-text cues. These checks model flat colors with an opaque background. Check other cases in the preview. If the project uses multiple themes, include separate names and pairs for the relevant themes.
- JSON export keeps the names, original values, and current draft values. Use it for selector-scoped source tokens and application formats. When the original names are distinct CSS custom properties at the root, the template also offers a CSS download.
