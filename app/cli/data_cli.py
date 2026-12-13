"""Steward's data, out of one instance and into another
(``app.services.system.portability``): a backup, a move, or a laptop caught
up to the server, as one archive."""

from pathlib import Path

import typer

from app.cli import theme

app = typer.Typer(help="Export and restore Steward's data.")
# stderr: ``export -`` writes the archive itself to stdout.
console = theme.console(stderr=True)


@app.command("export")
async def export_data(
    path: str = typer.Argument(
        ..., help="Where to write the archive (.jsonl.gz), or - for stdout."
    ),
) -> None:
    """Export Steward's data: the ledger, documents, mail, matters and
    insurance, with every file they name, as one portable archive."""
    from app.core.db import get_async_session
    from app.services.system import portability

    # Streamed out of a server over ssh, so nothing is written there.
    target = Path("/dev/stdout" if path == "-" else path)
    async with get_async_session(read_only=True) as session:
        counts, files = await portability.export_archive(session, target)
    _print_counts(f"Exported to {target.name}", counts, files)
    if path != "-":
        console.print(f"{target} ({target.stat().st_size / 1_000_000:.1f} MB)")


@app.command("restore")
async def restore_data(
    path: str = typer.Argument(..., help="An archive written by `data export`."),
    replace: bool = typer.Option(
        False,
        "--replace",
        help="Empty the tables the archive carries first. Without it an existing row is a refusal.",
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation."),
) -> None:
    """Load an archive into this instance."""
    from app.core.db import get_async_session
    from app.services.system import portability

    source = Path(path)
    try:
        header = portability.read_header(source)
    except (OSError, ValueError) as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(code=1) from exc
    console.print(f"{source.name}, written {header.get('created_at', 'at some point')}")
    if (
        replace
        and not yes
        and not typer.confirm(
            "This empties every table the archive carries first. Continue?"
        )
    ):
        console.print("Nothing was written.")
        raise typer.Exit(code=1)
    async with get_async_session() as session:
        try:
            counts, files, repairs = await portability.restore_archive(
                session, source, replace=replace
            )
        except Exception as exc:
            console.print(f"[red]Restore failed:[/] {exc}")
            raise typer.Exit(code=1) from exc
    _print_counts(f"Restored from {source.name}", counts, files)
    if repairs:
        console.print(
            "[yellow]Dropped references with nothing at the end of them:[/] "
            "the row is kept, the pointer is not."
        )
        for where, dropped in sorted(repairs.items(), key=lambda kv: -kv[1]):
            console.print(f"  {dropped:>6,}  {where}")


def _print_counts(title: str, counts: dict[str, int], files: int) -> None:
    """The rows an export or a restore moved, table by table, and the files."""
    from rich.table import Table as RichTable

    table = RichTable(title=title)
    table.add_column("Table")
    table.add_column("Rows", justify="right")
    for name, rows in sorted(counts.items(), key=lambda item: -item[1]):
        table.add_row(name, f"{rows:,}")
    table.add_row("[bold]total[/]", f"[bold]{sum(counts.values()):,}[/]")
    console.print(table)
    console.print(f"{files:,} files")
