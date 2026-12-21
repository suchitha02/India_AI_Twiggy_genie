from pathlib import Path

from dotenv import load_dotenv

# Read .env before any module reads os.environ. Variables already set (e.g. by the host
# or the tests) win over .env. The values are never printed.
load_dotenv(Path(__file__).parent.parent / ".env")
