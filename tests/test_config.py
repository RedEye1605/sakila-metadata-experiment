from pathlib import Path

import pytest

from text_to_sql.config import ConfigurationError, load_settings

ROOT = Path(__file__).resolve().parents[1]


def test_experiment_configuration_loads():
    settings = load_settings(ROOT / "configs/experiment.toml")
    assert settings.root == ROOT
    assert settings.experiment.conditions == ("S0", "S1", "S2", "S3")
    assert settings.inference.max_output_tokens + settings.inference.safety_margin_tokens < settings.inference.context_tokens


def test_condition_order_is_enforced(tmp_path):
    text = (ROOT / "configs/experiment.toml").read_text().replace('["S0", "S1", "S2", "S3"]', '["S1", "S0", "S2", "S3"]')
    path = tmp_path / "experiment.toml"
    path.write_text(text.replace('root = ".."', f'root = "{ROOT}"'))
    with pytest.raises(ConfigurationError):
        load_settings(path)
