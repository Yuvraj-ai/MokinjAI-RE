"""LangChain adapters for the tools an agent exposes to its model.

Every adapter returns a `BaseTool`; nothing here builds a graph or talks to a
provider. The sandbox stays synchronous, so the one blocking call is off-loaded
with `asyncio.to_thread` — the runtime's single hop, as the sandbox documents.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Annotated, Any, Awaitable, Callable, Literal

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, create_model

from app.crypto import decrypt_api_key
from app.models.external_database import ExternalDatabaseConnection
from app.schemas.tool import ParameterType, ToolSchema
from app.services import file_guides
from app.services.agent_dependencies import ResolvedSkills
from app.services.data_sources.mongo import describe as describe_mongo
from app.services.data_sources.mongo import run_find
from app.services.data_sources.mysql import describe as describe_mysql
from app.services.data_sources.mysql import DataSourceError as _MysqlDataSourceError  # noqa: F401
from app.services.data_sources.postgres import DataSourceError, describe, run
from app.services.data_sources.guard import GuardError
from app.services.data_sources.ssrf import BlockedHostError, assert_dial_allowed
from app.services.sandbox.fileops.reasons import render_status
from app.services.sandbox.session import SandboxSession

_PYTHON_TYPE: dict[str, Any] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
    "array": list,
    "object": dict,
    "null": type(None),
    "any": Any,
}

# A tool call must not hang the run forever: an unreachable MCP server or a
# wedged sandbox otherwise blocks the turn until the client gives up. The
# data-source tools carry their own database timeouts, so this is the ceiling
# for everything else.
TOOL_TIMEOUT_S = 60.0


class SubagentInput(BaseModel):
    task: str = Field(
        description="What the subagent should do, including any context it needs."
    )


def user_tool(schema: ToolSchema, session: SandboxSession) -> BaseTool:
    """A user-defined tool, executed in the run's sandbox by name."""

    async def call(**kwargs: Any) -> str:
        # An optional parameter the model left out must not become None: the
        # user's function may not accept an explicit None for it.
        supplied = {key: value for key, value in kwargs.items() if value is not None}
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(session.execute_tool, schema.name, supplied),
                timeout=TOOL_TIMEOUT_S,
            )
        except asyncio.TimeoutError:
            return f"Tool error (timeout): '{schema.name}' did not finish within {TOOL_TIMEOUT_S:g}s."
        if result.error is not None:
            return f"Tool error ({result.error.kind}): {result.error.message}"
        payload: dict[str, Any] = {
            "result": result.result,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }
        if getattr(session, "persist_output", False):
            payload.update(_delivery_fields(result.delivered, result.not_delivered))
        return json.dumps(payload, default=str)

    return StructuredTool(
        name=schema.name,
        description=schema.description,
        args_schema=_args_model(schema),
        coroutine=call,
    )


# Enough output for a table or a traceback, small enough that a runaway print cannot
# consume the context window. The marker is part of the contract: a silently cut result
# would look complete.
STDOUT_LIMIT = 20_000
TRUNCATION_MARKER = "\n… [truncated]"


def _truncate(text: str) -> str:
    return text if len(text) <= STDOUT_LIMIT else text[:STDOUT_LIMIT] + TRUNCATION_MARKER


# ---------------------------------------------------------------------------
# File tools: thin wrappers over the sandbox `fileop` job. The guards live in the
# kernel; a guard refusal comes back as normal text so it never counts as a tool failure.

RESERVED_TOOL_NAMES = frozenset(
    {
        "inspect_file",
        "list_files",
        "find_files",
        "grep_files",
        "read_file",
        "write_file",
        "edit_file",
        "file_format_guide",
        "office_recalculate",
        "office_render",
        "office_convert",
        "execute_python",
        "read_skill",
    }
)
FILEOP_TIMEOUT_S = 30.0
GREP_TIMEOUT_S = 10.0
GREP_TIMEOUT_TEXT = (
    "the search took too long; simplify the pattern or use literal=true"
)


class InspectFileInput(BaseModel):
    path: str = Field(description="File path, relative to the sandbox root (library files and your outputs).")


class ListFilesInput(BaseModel):
    path: str = Field(default=".", description="Folder to list.")
    recursive: bool = Field(default=False, description="Also list sub-folders.")
    limit: int = Field(default=200, description="Most entries to return.")
    offset: int = Field(default=0, description="Entries to skip (for the next page).")


class FindFilesInput(BaseModel):
    pattern: str = Field(description="Glob such as '*.csv' or '**/*.md'.")
    path: str = Field(default=".", description="Folder to search from.")
    limit: int = Field(default=100, description="Most matches to return.")


class GrepFilesInput(BaseModel):
    pattern: str = Field(description="Regular expression (or plain text with literal=true).")
    path: str = Field(default=".", description="File or folder to search.")
    glob: str | None = Field(default=None, description="Only files whose name matches this glob.")
    literal: bool = Field(default=False, description="Treat the pattern as plain text.")
    output: Literal["files", "content", "count"] = Field(
        default="files", description="'files' lists matching files, 'content' shows lines, 'count' counts."
    )
    context: int = Field(default=0, description="Lines of context around each match (content only).")
    limit: int = Field(default=100, description="Most results to return.")


class ReadFileInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    path: str = Field(description="File to read.")
    offset: int = Field(default=1, description="First line, row, paragraph or slide to show (1-based).")
    limit: int = Field(default=200, description="How many lines, rows, paragraphs or slides to show.")
    pages: str | None = Field(default=None, description="PDF pages such as '3-4'.")
    sheet: str | None = Field(default=None, description="Spreadsheet sheet name.")
    range: str | None = Field(default=None, description="Spreadsheet cell range such as 'A1:F20'.")
    as_: Literal["auto", "images"] = Field(
        default="auto", alias="as", description="'images' shows PDF pages or a picture as images."
    )


class WriteFileInput(BaseModel):
    path: str = Field(description="Plain file name for the new file (.txt .md .csv .json .html .svg .py).")
    content: str = Field(description="The whole file content.")
    overwrite: bool = Field(default=False, description="Replace the file if it exists (read it first).")


class EditFileInput(BaseModel):
    path: str = Field(description="Text file to edit (read it first).")
    old_string: str = Field(description="Exact text to replace.")
    new_string: str = Field(description="Replacement text.")
    replace_all: bool = Field(default=False, description="Replace every match, not just a unique one.")


def _fileop_tool(
    session: SandboxSession,
    *,
    name: str,
    op: str,
    description: str,
    schema: type[BaseModel],
    tool_images: bool = False,
    timeout: float = FILEOP_TIMEOUT_S,
) -> BaseTool:
    async def call(**kwargs: Any) -> Any:
        args = {key: value for key, value in kwargs.items() if value is not None}
        if "as_" in args:
            args["as"] = args.pop("as_")
        if op == "read" and not tool_images:
            args["images"] = False
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(session.execute_fileop, op, args, timeout),
                timeout=TOOL_TIMEOUT_S,
            )
        except asyncio.TimeoutError:
            return f"Tool error (timeout): '{name}' did not finish within {TOOL_TIMEOUT_S:g}s."
        if result.error is not None:
            if op == "grep" and result.error.kind == "timeout":
                return GREP_TIMEOUT_TEXT
            return f"Tool error ({result.error.kind}): {result.error.message}"
        if tool_images and result.images:
            return [
                {"type": "text", "text": result.text},
                *(
                    {"type": "image", "base64": image["base64"], "mime_type": image["mime_type"]}
                    for image in result.images
                ),
            ]
        return result.text

    return StructuredTool(name=name, description=description, args_schema=schema, coroutine=call)


def file_read_tools(session: SandboxSession, *, tool_images: bool) -> list[BaseTool]:
    """inspect, list, find, grep and read over the sandbox's files."""
    footer = "Results end with a [fileops: ...] line giving the exact next call."
    return [
        _fileop_tool(
            session, name="inspect_file", op="inspect", schema=InspectFileInput,
            description="Show a file's type, size and structure (sheets, pages, dimensions) without reading its content. " + footer,
        ),
        _fileop_tool(
            session, name="list_files", op="list", schema=ListFilesInput,
            description="List the files available to you: attached library files and files you wrote. " + footer,
        ),
        _fileop_tool(
            session, name="find_files", op="find", schema=FindFilesInput,
            description="Find files by name with a glob pattern. " + footer,
        ),
        _fileop_tool(
            session, name="grep_files", op="grep", schema=GrepFilesInput, timeout=GREP_TIMEOUT_S,
            description="Search text files for a pattern. " + footer,
        ),
        _fileop_tool(
            session, name="read_file", op="read", schema=ReadFileInput, tool_images=tool_images,
            description=(
                "Read a file: text, CSV, Excel, Word, PowerPoint, PDF or an image. "
                "Read a file before editing it. " + footer
            ),
        ),
    ]


def file_write_tools(session: SandboxSession) -> list[BaseTool]:
    """write_file and edit_file for text files in the run's output."""
    return [
        _fileop_tool(
            session, name="write_file", op="write", schema=WriteFileInput,
            description=(
                "Create a text file (.txt .md .csv .json .html .svg .py) that is delivered to the user. "
                "Use execute_python for other formats."
            ),
        ),
        _fileop_tool(
            session, name="edit_file", op="edit", schema=EditFileInput,
            description="Replace exact text in a text file you have read. The result shows the diff.",
        ),
    ]


OFFICE_TOOL_TIMEOUT_S = 150.0


class OfficeRecalculateInput(BaseModel):
    path: str = Field(description="Workbook to recalculate (.xlsx or .xls), from the sandbox files.")


class OfficeRenderInput(BaseModel):
    path: str = Field(description="Office document to look at (spreadsheet, document or presentation).")
    pages: str | None = Field(default=None, description="Pages or slides such as '1-3'.")
    sheet: str | None = Field(default=None, description="Spreadsheet sheet name.")
    range: str | None = Field(default=None, description="Spreadsheet cell range such as 'A1:F20'.")
    dpi: int = Field(default=100, description="Image resolution; at most 150.")


class OfficeConvertInput(BaseModel):
    path: str = Field(description="Office file to convert, for example an old .doc, .xls or .ppt.")
    to: Literal["docx", "xlsx", "pptx"] = Field(description="Target format.")


def _office_tool(
    session: SandboxSession,
    *,
    name: str,
    mode: str,
    description: str,
    schema: type[BaseModel],
    tool_images: bool = False,
) -> BaseTool:
    async def call(**kwargs: Any) -> Any:
        args = {key: value for key, value in kwargs.items() if value is not None}
        if mode == "render":
            args["images"] = bool(tool_images)
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(session.run_office, mode, args),
                timeout=OFFICE_TOOL_TIMEOUT_S,
            )
        except asyncio.TimeoutError:
            return f"Tool error (timeout): '{name}' did not finish within {OFFICE_TOOL_TIMEOUT_S:g}s."
        if result.error is not None:
            return f"Tool error ({result.error.kind}): {result.error.message}"
        if tool_images and result.images:
            return [
                {"type": "text", "text": result.text},
                *(
                    {"type": "image", "base64": image["base64"], "mime_type": image["mime_type"]}
                    for image in result.images
                ),
            ]
        return result.text

    return StructuredTool(name=name, description=description, args_schema=schema, coroutine=call)


def office_tools(session: SandboxSession, *, tool_images: bool, write: bool) -> list[BaseTool]:
    """office_render, plus office_recalculate and office_convert when the run may write files."""
    render = _office_tool(
        session, name="office_render", mode="render", schema=OfficeRenderInput, tool_images=tool_images,
        description=(
            "Render pages of a spreadsheet, document or presentation to images so you can see layout "
            "and charts. Works on a copy; the original is not changed."
        ),
    )
    if not write:
        return [render]
    return [
        _office_tool(
            session, name="office_recalculate", mode="recalculate", schema=OfficeRecalculateInput,
            description=(
                "Recalculate every formula in a workbook and list cells that show errors. "
                "The workbook is rewritten by LibreOffice and delivered as a new file, which can drop "
                "shapes and slicers; the result names anything dropped."
            ),
        ),
        render,
        _office_tool(
            session, name="office_convert", mode="convert", schema=OfficeConvertInput,
            description=(
                "Convert an office file to docx, xlsx or pptx (for example an old .doc to .docx). "
                "The converted copy is delivered as a new file; features that do not convert are named."
            ),
        ),
    ]


def _delivery_fields(delivered: list[dict], not_delivered: list[dict]) -> dict[str, Any]:
    """The persist-mode fields a model sees after a call: what reached the user and what did not."""
    return {
        "delivered": [item["name"] for item in delivered],
        "not_delivered": [{"name": item["name"], "reason": item["reason"]} for item in not_delivered],
        "status": render_status(delivered, not_delivered),
    }


def _coerce_format(value: object) -> str:
    """A bad argument value is answered as text, so it must never fail validation."""
    return "" if value is None else str(value)


class FileFormatGuideInput(BaseModel):
    format: Annotated[str, BeforeValidator(_coerce_format)] = Field(
        description="One of: xlsx, docx, pptx, pdf."
    )


def file_format_guide_tool(*, office: bool = False) -> BaseTool:
    """The instruction pack for one file format, read from disk on each call."""

    def file_format_guide(format: str) -> str:
        return file_guides.get_guide(format, office=office)

    return StructuredTool.from_function(
        func=file_format_guide,
        name="file_format_guide",
        description=(
            "Return the instruction pack for a file format: how the installed Python libraries "
            "behave and the mistakes to avoid. Call it for the format before writing code that "
            "reads, edits or creates an xlsx, docx, pptx or pdf file. "
            "Formats: xlsx, docx, pptx, pdf."
        ),
        args_schema=FileFormatGuideInput,
    )


_PYTHON_BASE = (
    "Run Python to inspect or transform the files attached to this agent. "
    "Mounted read-only in /app/data: {mounted}. "
)
_GUIDE_HINT = (
    "Before writing code for an xlsx, docx, pptx or pdf file, call file_format_guide for that format. "
)
_PYTHON_TAIL = (
    "pandas, openpyxl, python-docx and pypdf are "
    "installed. There is no network. Print summaries and aggregates, not whole "
    "dataframes or whole files. An exception returns its traceback verbatim. "
    "The default timeout is 30 seconds."
)


def _python_description(mode: str, mounted: str) -> str:
    base = _PYTHON_BASE.format(mounted=mounted)
    if mode == "persist":
        return (
            base
            + "/app/work is writable scratch; files you save in /app/output last for the run, "
            "are checked after each call and are listed as delivered or not delivered. "
            + _GUIDE_HINT
            + _PYTHON_TAIL
        )
    if mode == "files":
        return base + "/app/work is writable scratch. " + _GUIDE_HINT + _PYTHON_TAIL
    return (
        base
        + "/app/work is writable scratch; files written to /app/output are captured "
        "and returned by name. " + _PYTHON_TAIL
    )


def sandbox_python_tool(
    session: SandboxSession,
    filenames: list[str],
    *,
    mode: Literal["legacy", "files", "persist"] = "legacy",
) -> BaseTool:
    """Run Python in the run's sandbox, with the run's files mounted for reading."""

    mounted = ", ".join(filenames) if filenames else "none"

    async def execute_python(code: str) -> str:
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(session.execute_python, code),
                timeout=TOOL_TIMEOUT_S,
            )
        except asyncio.TimeoutError:
            return json.dumps(
                {
                    "stdout": "",
                    "stderr": f"timed out after {TOOL_TIMEOUT_S:g}s",
                    "ok": False,
                    "error": "timeout",
                    "files": [],
                }
            )
        payload: dict[str, Any] = {
            "stdout": _truncate(result.stdout),
            "stderr": _truncate(result.stderr),
            "ok": result.error is None,
            "error": result.error.message if result.error is not None else None,
            "files": [row.name for row in result.generated_files],
        }
        if mode == "persist":
            delta = result.delta or {}
            payload["files"] = [*delta.get("added", []), *delta.get("changed", [])]
            payload.update(_delivery_fields(result.delivered, result.not_delivered))
        return json.dumps(payload)

    return StructuredTool(
        name="execute_python",
        description=_python_description(mode, mounted),
        args_schema=create_model("SandboxPythonInput", code=(str, Field(description="Python source to run."))),
        coroutine=execute_python,
    )


def read_skill_tool(resolved: ResolvedSkills) -> BaseTool:
    contents = {name.lower(): body for name, body in resolved.contents.items()}

    def read_skill(name: str) -> str:
        """Return the full instructions for one of the agent's skills."""
        return contents.get(name.strip().lower(), f"No skill named '{name}'.")

    return StructuredTool.from_function(
        func=read_skill,
        name="read_skill",
        description=(
            "Return the full instructions for one of the agent's skills. "
            "The skill menu lists the names."
        ),
    )


def subagent_tool(
    *,
    agent_id: str,
    name: str,
    description: str | None,
    run: Callable[[str], Awaitable[str]],
) -> BaseTool:
    async def call(task: str) -> str:
        return await run(task)

    return StructuredTool.from_function(
        coroutine=call,
        name=_subagent_tool_name(name, agent_id),
        description=description or f"Delegate a task to the {name} agent.",
        args_schema=SubagentInput,
    )


def _args_model(schema: ToolSchema) -> type[BaseModel]:
    fields: dict[str, Any] = {}
    for parameter in schema.parameters:
        annotation = _annotation(parameter.type, parameter.items_type)
        if parameter.required:
            fields[parameter.name] = (annotation, Field(description=parameter.description))
        else:
            fields[parameter.name] = (
                annotation | None,
                Field(default=None, description=parameter.description),
            )
    return create_model(f"{schema.name}_input", **fields)


def _annotation(kind: ParameterType, items_type: str | None) -> Any:
    if kind == "array":
        return list[_PYTHON_TYPE.get(items_type or "any", Any)]
    return _PYTHON_TYPE.get(kind, Any)


def _subagent_tool_name(name: str, agent_id: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_")[:40] or "agent"
    return f"ask_{slug}_{agent_id[:4]}"


# ---------------------------------------------------------------------------
# External data sources (D2, D4, D6): host-side, in-process tools. The Docker
# sandbox never sees a URI — these run where the credentials already live.

QUERY_DATA_SOURCE = "query_data_source"
QUERY_DOCUMENT_DATA_SOURCE = "query_document_data_source"
DESCRIBE_DATA_SOURCE = "describe_data_source"


class _QueryDataSourceInput(BaseModel):
    connection_id: str = Field(description="The connection_id of the data source to query.")
    sql: str = Field(
        description="A single read-only SELECT statement. Only the tables listed for this "
        "data source may appear in the query."
    )


class _QueryDocumentDataSourceInput(BaseModel):
    connection_id: str = Field(description="The connection_id of the data source to query.")
    collection: str = Field(description="The collection to read from. Only collections listed for this data source may be used.")
    filter: str = Field(
        description='A JSON object — the find() query document, e.g. {"status": "paid", "total": {"$gt": 100}}. {} matches every document.'
    )
    projection: str | None = Field(
        default=None,
        description='Optional JSON object of fields to include or exclude, e.g. {"total": 1}. Plain field names only.',
    )
    limit: int | None = Field(default=None, description="Optional cap on documents (at most 200).")


class _DescribeDataSourceInput(BaseModel):
    connection_id: str = Field(description="The connection_id of the data source to describe.")


def _matching(connections, connection_id: str):
    """The attached connection with this id, or None."""
    for connection, _tables in connections:
        if connection.id == connection_id:
            return connection
    return None


def query_data_source_tool(
    connections: list[tuple["ExternalDatabaseConnection", list[str]]],
    agent_id: str | None = None,
) -> BaseTool:
    """One read-only SELECT against any attached SQL connection.

    One tool per KIND, not per connection: the tool dispatches on
    connection_id, so two attached Postgres connections no longer collide on
    the shared tool name (the dedupe in build_tools used to drop the second).
    """
    names = ", ".join(f"{connection.name} ({', '.join(tables)})" for connection, tables in connections)

    async def call(connection_id: str, sql: str) -> str:
        connection = _matching(connections, connection_id)
        if connection is None:
            return f"Unknown data source: {connection_id}"
        tables = next(t for c, t in connections if c.id == connection.id)
        uri = decrypt_api_key(connection.encrypted_uri)
        try:
            assert_dial_allowed(uri)
        except BlockedHostError as exc:
            return f"Connection refused: {exc}"
        try:
            result = await asyncio.wait_for(
                run(
                    uri,
                    sql,
                    tables,
                    agent_id=agent_id,
                    connection_id=connection.id,
                    dialect=connection.kind,
                ),
                timeout=TOOL_TIMEOUT_S,
            )
        except asyncio.TimeoutError:
            return f"Query failed: the query timed out after {TOOL_TIMEOUT_S:g}s."
        except GuardError as exc:
            return f"Query refused: {exc.reason}"
        except DataSourceError as exc:
            return f"Query failed: {exc}"
        return json.dumps(
            {
                "columns": result.columns,
                "rows": result.rows,
                "row_count": result.row_count,
                "truncated": result.truncated,
            },
            default=str,
        )

    return StructuredTool(
        name=QUERY_DATA_SOURCE,
        description=(
            f"Run one read-only SELECT against an attached SQL data source. "
            f"Attached: {names}. The connection_id picks the database; only its "
            f"listed tables may appear in the query."
        ),
        args_schema=_QueryDataSourceInput,
        coroutine=call,
    )


def query_document_data_source_tool(
    connections: list[tuple["ExternalDatabaseConnection", list[str]]],
    agent_id: str | None = None,
) -> BaseTool:
    """One read-only find() against any attached MongoDB connection."""
    names = ", ".join(f"{connection.name} ({', '.join(tables)})" for connection, tables in connections)

    async def call(
        connection_id: str, collection: str, filter: str,
        projection: str | None = None, limit: int | None = None,
    ) -> str:
        connection = _matching(connections, connection_id)
        if connection is None:
            return f"Unknown data source: {connection_id}"
        tables = next(t for c, t in connections if c.id == connection.id)
        uri = decrypt_api_key(connection.encrypted_uri)
        database = connection.database_name
        try:
            assert_dial_allowed(uri)
        except BlockedHostError as exc:
            return f"Connection refused: {exc}"
        try:
            result = await asyncio.wait_for(
                run_find(
                    uri,
                    database,
                    collection,
                    tables,
                    filter,
                    projection,
                    limit,
                    agent_id=agent_id,
                    connection_id=connection.id,
                ),
                timeout=TOOL_TIMEOUT_S,
            )
        except GuardError as exc:
            return f"Query refused: {exc.reason}"
        except DataSourceError as exc:
            return f"Query failed: {exc}"
        return json.dumps(
            {
                "collection": collection,
                "fields": result.columns,
                "documents": result.rows,
                "row_count": result.row_count,
                "truncated": result.truncated,
            },
            default=str,
        )

    return StructuredTool(
        name=QUERY_DOCUMENT_DATA_SOURCE,
        description=(
            f"Run one read-only find() against an attached MongoDB data source. "
            f"Attached: {names}. The connection_id picks the database; only its "
            f"listed collections may be queried; the filter is a JSON object."
        ),
        args_schema=_QueryDocumentDataSourceInput,
        coroutine=call,
    )


def describe_data_source_tool(
    sql_connections: list[tuple["ExternalDatabaseConnection", list[str]]],
    document_connections: list[tuple["ExternalDatabaseConnection", list[str]]],
) -> BaseTool:
    """The live table/collection list, dispatching on the connection's kind."""
    all_connections = sql_connections + document_connections
    names = ", ".join(connection.name for connection, _tables in all_connections)

    async def call(connection_id: str) -> str:
        connection = _matching(all_connections, connection_id)
        if connection is None:
            return f"Unknown data source: {connection_id}"
        uri = decrypt_api_key(connection.encrypted_uri)
        try:
            assert_dial_allowed(uri)
        except BlockedHostError as exc:
            return f"Connection refused: {exc}"
        try:
            if connection.kind == "mongodb":
                schema = await describe_mongo(uri, database=connection.database_name)
            elif connection.kind == "mysql":
                schema = await describe_mysql(uri)
            else:
                schema = await describe(uri)
        except DataSourceError as exc:
            return f"Describe failed: {exc}"
        return json.dumps(
            {
                "tables": [
                    {
                        "schema": table.schema,
                        "name": table.name,
                        "columns": [
                            {"name": c.name, "type": c.type, "nullable": c.nullable}
                            for c in table.columns
                        ],
                    }
                    for table in schema
                ]
            },
            default=str,
        )

    return StructuredTool(
        name=DESCRIBE_DATA_SOURCE,
        description=(
            f"List the tables/collections of an attached data source. "
            f"Attached: {names}. Only the listed names are queryable."
        ),
        args_schema=_DescribeDataSourceInput,
        coroutine=call,
    )
