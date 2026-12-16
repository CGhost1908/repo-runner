"""Fix #122: Streamlit/Gradio importu dosyanin derinlerinde olsa da bulunur."""
from backend.services.detector import StackDetector


def test_late_streamlit_import_in_large_single_file(tmp_path):
    # Insideofcub/job-hunter-agent: 129 KB tek dosya, 'import streamlit' 94. KB'ta (fonksiyon icinde)
    (tmp_path / "requirements.txt").write_text("streamlit\npandas\n", encoding="utf-8")
    body = "# filler\n" * 12000 + "def ui():\n    import streamlit as st\n    st.title('x')\n"
    (tmp_path / "job_hunter_agent.py").write_text(body, encoding="utf-8")
    assert len(body) > 90_000
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "streamlit"
    assert info.run_command.startswith("python -m streamlit run job_hunter_agent.py")
