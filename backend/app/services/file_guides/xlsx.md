# xlsx workbooks (openpyxl, pandas, xlsxwriter)

- A formula written by openpyxl has no cached value. `data_only=True` and pandas read it as `None` or `NaN` until the file is recalculated.
- Loading with `data_only=True` and then saving replaces the formulas with their values for good. Load the file twice, once normally and once with `data_only=True`, and save only the copy that holds formulas.
- An `.xlsm` file loses its macros unless you load it with `keep_vba=True`.
- Saving drops shapes, text boxes and slicers. Tell the user when the input had them.
- A merged range keeps its value in the anchor cell (the top-left cell). The other cells of the range are empty.
- Write newer functions with their stored name, for example `=_xlfn.XLOOKUP(...)`; without the `_xlfn.` prefix the spreadsheet application shows a name error.
- Percentages are stored as fractions (`0.25`) with `number_format = "0%"`.
- Set `number_format` on every new formula cell; a formula cell has no format of its own.
- Text from a user or a document that starts with `=`, `+`, `-`, `@`, a tab or a carriage return can run as a formula (formula injection). Assign the value, then set `cell.data_type = "s"` so it is stored as text.
- Do not rename `.xls`, `.xlsb`, encrypted or macro-enabled files to `.xlsx`. Say they cannot be opened here.
- Use `read_only=True` for large files. A read-only workbook cannot be saved.
{{office}}
- After you save a workbook that has formulas, call `office_recalculate` on it. It fills the cached values and lists the cells that hold errors. Recalculation rewrites the workbook and can drop shapes and slicers; report that if the file had them.
{{/office}}
{{^office}}
- This image cannot recalculate. Formula cells show no value until the user opens the file in a spreadsheet application. If the numbers are needed now, compute them in Python and say so.
{{/office}}
