# Application typography

Research Labs uses **IBM Plex Sans** for its interface and reading text, and
**IBM Plex Mono** for code. Both are bundled locally, support Vietnamese and
use the SIL Open Font License in `IBM-Plex-OFL.txt`. No font installation,
remote font service or network access is required when the app runs.

- Body: IBM Plex Sans Regular, 14 px; reading paragraphs: 15 px.
- Controls: Medium; section labels: SemiBold; page titles: Bold.
- Italic prose uses the bundled true Italic face.
- Code: IBM Plex Mono Regular, 13 px. Progress messages use Sans for readability.

Source files:

- [IBM Plex](https://github.com/IBM/plex), `packages/plex-sans/fonts/complete/ttf/`
  (Regular, Medium, SemiBold, Bold, Italic).
- [Google Fonts / IBM Plex Mono](https://github.com/google/fonts/tree/main/ofl/ibmplexmono)
  (Regular).

Other suitable choices considered: **Source Sans 3** for long reading sessions
and **Segoe UI** for native Windows interfaces. IBM Plex was selected for its
matching Sans/Mono families, technical tone and complete Vietnamese glyphs.

The retired Lato and Manrope font binaries have been removed. Their license files
remain for historical artwork attribution, including the outlined README banner.
