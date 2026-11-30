# docx documents (python-docx)

- Setting `paragraph.text` flattens the formatting of its runs into one. To change wording and keep the look, edit the text of the runs.
- A phrase can be split across several runs. Search the joined paragraph text, then edit the runs the phrase touches.
- Plain paragraph iteration does not reach headers, footers, text boxes, fields or tracked changes. Headers and footers are on `section.header` and `section.footer`. Text boxes, fields and tracked changes cannot be reached; say so instead of guessing.
- Comments can be added with `document.add_comment(runs, text=..., author=...)`. There is no API for tracked changes (insertions and deletions).
- Use styles (`Heading 1`, `List Bullet`) and not typed bullet characters or manual font sizes for structure.
- Set page size and margins on the section explicitly; a new document starts with the library's default page.
- The layout of the finished pages cannot be seen from the code.
{{office}}
- To check layout, save the file and call `office_render` on it, then look at the pages.
{{/office}}
{{^office}}
- You cannot see the layout here. After a layout change, tell the user that layout was not checked.
{{/office}}
