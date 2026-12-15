"""Remove leftovers of interrupted live runs: ``python -m tests.live.cleanup``.

Deletes ``kt-``/``ke-`` cards and ``kt-`` labels, removes ``kt-`` lists (open or archived) through a purge board and
removes any kankan registry block.
The workflow lists and labels of the live agents run stay.
"""

import sys

from kankan.errors import KankanError
from kankan.init import parse_board_url
from kankan.trello import TrelloClient
from tests.live.conftest import live_config
from tests.live import e2e_support as es


def main() -> int:
    config = live_config()
    if config is None:
        print("no test board configured")
        return 1
    url, key, token = config
    client = TrelloClient(key, token)
    try:
        board_ref = parse_board_url(url)
        with es.live_board_lock(board_ref, wait=False):
            board = client.board(board_ref)
            if not es.marked_test_board(board):
                print(f"board description lacks {es.TEST_BOARD_MARKER!r}: refusing")
                return 3
            result = es.cleanup_board(client, board)
    except es.LiveBoardInUse as err:
        print(err)
        return 1
    except KankanError as err:
        result = es.CleanupResult()
        result.failure("read test board for cleanup", err)
    for action in result.lines():
        print(action)
    if result.errors:
        print("cleanup incomplete")
        return 1
    print("cleanup done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
