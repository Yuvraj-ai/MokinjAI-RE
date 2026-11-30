# pptx presentations (python-pptx)

- python-pptx cannot duplicate a slide. Add a new slide from the layout and copy the content you need.
- Setting `text_frame.text` loses the formatting of the runs. Edit the text of the runs to keep the look.
- `add_picture` rejects SVG. It accepts an EMF file but labels it as WMF, which PowerPoint may not open. Convert vector images (SVG, EMF) to PNG or JPEG first.
- A placeholder and a free shape are different things. Fill placeholders through `slide.placeholders`; a free text box is added with `shapes.add_textbox`.
- Simple text-frame iteration does not reach text inside group shapes, charts or SmartArt. Recurse into group shapes; SmartArt text cannot be read, so say so.
- Text overflow cannot be seen from the code.
- Do structural edits (adding, moving and deleting slides and shapes) before content edits, so later steps work on stable positions.
- Colours are hex strings written without a # sign: `RGBColor.from_string("FF0000")`, never with a # sign.
{{office}}
- To check overflow and layout, save the file and call `office_render` on it.
{{/office}}
{{^office}}
- You cannot see the slides here. Tell the user that overflow was not checked.
{{/office}}
