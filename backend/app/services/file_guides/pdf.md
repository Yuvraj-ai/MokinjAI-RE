# pdf files (pypdf, pdfplumber, pypdfium2, reportlab)

- Read text with `pypdf`, tables with `pdfplumber`, and page images with `pypdfium2`.
- A scanned PDF has no text layer. Text extraction returns an empty string for it. Say so; do not invent text.
- Create new PDFs with `reportlab` (`Canvas` for fixed positions, Platypus for flowing documents).
- reportlab evaluates markup inside `Paragraph` text. Escape user and document text first with `xml.sax.saxutils.escape`. Its safe-eval flaws (for example CVE-2023-33733) were fixed in 5.1.0, the pinned minimum.
- Wrap table cells in `Paragraph` so long text wraps inside the cell instead of running out of it.
- Register a Unicode font before you write any non-ASCII text: `pdfmetrics.registerFont(TTFont("DejaVuSans", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))`, and `DejaVuSans-Bold.ttf` in the same folder for bold. Set that font on every style you use.
- DejaVu covers Latin, Greek and Cyrillic. It has no CJK glyphs, so Chinese, Japanese and Korean text cannot be rendered here. Say so.
- An existing DOCX, XLSX or PPTX file cannot be converted to PDF here. Say so, or build the PDF from the data.
