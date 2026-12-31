"""Play or record Flip 7 in a browser: python3 -m flip7"""

import argparse
import webbrowser
from pathlib import Path

from .web import DEFAULT_GAMES_DIR, Table, create_server


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="flip7", description="Play or record Flip 7 in a browser."
    )
    parser.add_argument("--port", type=int, default=8777, help="default: 8777")
    parser.add_argument("--no-browser", action="store_true", help="don't open a browser")
    parser.add_argument(
        "--games-dir",
        type=Path,
        default=DEFAULT_GAMES_DIR,
        help="where recorded games are saved (default: %(default)s)",
    )
    args = parser.parse_args()

    try:
        server = create_server(args.port, Table(args.games_dir))
    except OSError as error:
        parser.exit(1, f"Can't use port {args.port}: {error.strerror}. Try --port 0.\n")

    url = f"http://localhost:{server.server_address[1]}"
    print(f"Flip 7 is running at {url} (press Ctrl+C to stop)", flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
