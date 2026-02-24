import click

from .automation import run_search
from .ui import show_test_data_modal


@click.group(help="Automation helpers for dsg-mlevents-auto.")
def main():
    pass


@main.command("search")
@click.option(
    "--url",
    default=None,
    help="Optional override URL. By default uses the Store selection.",
)
@click.option(
    "--headed/--headless",
    default=True,
    show_default=True,
    help="Run with a visible browser window.",
)
@click.option(
    "--slow-mo",
    default=0,
    type=int,
    show_default=True,
    help="Slow down actions in milliseconds (useful for debugging).",
)
@click.option(
    "--keep-open/--close",
    default=False,
    show_default=True,
    help="Keep the browser open after saving payloads.",
)
def search_cmd(
    url: str,
    headed: bool,
    slow_mo: int,
    keep_open: bool,
):
    """Open the site, search for a term, and save a screenshot."""
    data = show_test_data_modal()
    if data is None:
        click.echo("Canceled.")
        return

    store = data["store"]
    store_url_map = {
        "DSG": "https://preview.dickssportinggoods.com/homr",
        "PL": "https://preview.publiclands.com/homr",
        "GG": "https://preview.golfgalaxy.com/homr",
    }
    target_url = url or store_url_map.get(store)
    if not target_url:
        raise click.ClickException(f"Store no soportada: {store}")

    browse_path = None
    if data["search_type"] == "Search":
        query = data["term"]
    else:
        family_page = data["family_page"]
        if family_page.startswith("http://") or family_page.startswith("https://"):
            target_url = family_page
        else:
            browse_path = family_page
        query = None

    result = run_search(
        url=target_url,
        query=query,
        browse_path=browse_path,
        store=store,
        search_type=data["search_type"],
        apply_filters=data["apply_filters"],
        sort_value=data["sort"],
        size_value=data["size"],
        search_mode=data.get("search_mode"),
        navigate_to_other_page=data.get("navigate_to_other_page", False),
        navigate_to_page=int(data.get("navigate_to_page", 1)),
        keep_open=keep_open,
        headless=not headed,
        slow_mo=slow_mo,
    )
    click.echo(f"Store: {store}")
    click.echo(f"URL: {target_url}")
    click.echo(f"Search Type: {data['search_type']}")
    if result.payload_paths:
        click.echo("Saved payloads:")
        for path in result.payload_paths:
            click.echo(f"- {path}")
    else:
        click.echo("No matching ml/v1/events fetch requests were captured.")


if __name__ == "__main__":
    main()
