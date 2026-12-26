import os
import sys
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'cupboard-bot'


def configure_bot() -> None:
    """Load config once with test settings before importing bot modules."""
    if str(SOURCE) not in sys.path:
        sys.path.insert(0, str(SOURCE))

    settings = {
        'BOT_TOKEN': '123:test',
        'MAIN_CHAT_ID': '-1001',
        'GIFT_CHAT_ID': '-1002',
    }
    with patch('dotenv.load_dotenv'), patch.dict(os.environ, settings, clear=True):
        import config
