"""The batched experiment uses its own Gemini key, from a separate Google project, so it does not spend the app's quota.

The key is read ONLY from scripts/tuning_harness/.env.experiment (git-ignored), variable GEMINI_API_KEY_EXPERIMENT. If the file or the
variable is missing this stops: there is no fallback to the app's key. The key is never printed or saved.
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
KEY_FILE = os.path.join(HERE, ".env.experiment")
VARIABLE = "GEMINI_API_KEY_EXPERIMENT"
# every variable services/gemini.py reads a key from, apart from the one set below
OTHER_KEY_VARIABLES = ("GOOGLE_API_KEY", "GEMINI_API_KEY_FALLBACK", "GEMINI_API_KEY_FALLBACK_2")


def use_experiment_key(path: str = KEY_FILE) -> None:
    """Makes the experiment key the only key the client can see. Call it before any request; raises SystemExit when there is none."""
    if not os.path.isfile(path):
        raise SystemExit(f"Stopped: {path} is missing. Put {VARIABLE}=<key from a separate project> in it. The app's key is not used.")
    key = ""
    with open(path, encoding="utf-8-sig") as handle:
        for line in handle:
            name, _, value = line.strip().partition("=")
            if name.strip() == VARIABLE:
                key = value.strip().strip('"').strip("'")
    if not key:
        raise SystemExit(f"Stopped: {path} has no value for {VARIABLE}. The app's key is not used.")
    os.environ["GEMINI_API_KEY"] = key
    for name in OTHER_KEY_VARIABLES:
        os.environ[name] = ""   # set, not removed: a later load_dotenv() does not overwrite a variable that exists
