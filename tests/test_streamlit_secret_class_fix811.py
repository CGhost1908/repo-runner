"""Fix #811: Streamlit gizli degeri eksikse neden 'baska yerde dinliyor' degil, eksik gizli degerdir (saccofrancesco/crosswords)."""
from tools.trials.classify import classify_log

LOG = """  You can now view your Streamlit app in your browser.
  URL: http://0.0.0.0:8301
streamlit.errors.StreamlitSecretNotFoundError: No secrets found. Valid paths for a secrets.toml file or secret directories are: x
"""


def test_missing_streamlit_secret():
    assert classify_log(LOG.splitlines(), "start") == "missing_env_or_secret"
