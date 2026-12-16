# IBM Carbon in SwarmofHope

The web app uses the IBM Carbon Design System (v11). There is no build step.

- `swarmofhope/web/carbon.css` holds the Carbon theme tokens and the components the app uses.
  Light mode uses the Carbon "white" theme and dark mode uses "g100", with the token values
  of `@carbon/themes` 11.87.0. High-contrast mode makes the borders and secondary text stronger.
- The components follow Carbon's own shapes: square corners, a 2px inset focus ring, fields with
  a bottom border, a 48px UI shell header, a side nav, modals, inline notifications, tags,
  progress bars and a content switcher.
- Icons are paths from `@carbon/icons` 11.93.0 (Apache License 2.0), in `swarmofhope/web/app.js`.
  The app mark is the crystal structure of diamond, white on Carbon blue 60 (see
  `tools/make_icons.py`).
- Typography is SwarmofHope's own, not IBM Plex: Cormorant Garamond for display text
  (bundled in `web/fonts`, SIL Open Font License), the system sans for body text and the
  system monospace for codes.

`tools/make_icons.py` draws the PNG app icons (home screen and Mac app) from the same mark.
