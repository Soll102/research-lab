import json
from pathlib import Path
import shutil
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


@pytest.mark.parametrize('name,template',[('cvpr-2027-review','cvpr'),('iclr-2026-review','iclr')])
def test_style_presence_never_certifies_rules(name,template):
    from core.venue_profiles import resolve_profile,profile_sha256
    p=resolve_profile(name)
    assert p['template']==template and p['page_rule'] is None and p['rules_status']=='rules_unverified'
    assert p['style_files'] and len(profile_sha256(p))==64


def test_generic_and_unknown_profiles():
    from core.venue_profiles import resolve_profile
    assert resolve_profile('generic')['conference_compliance'] is False
    with pytest.raises(ValueError):resolve_profile('made-up')


def test_frozen_assets_and_style_drift(tmp_path,monkeypatch):
    from core.venue_profiles import resolve_profile
    assets=Path(__file__).resolve().parents[1]/'assets/latex'
    shutil.copytree(assets,tmp_path/'assets/latex')
    monkeypatch.setattr(sys,'_MEIPASS',str(tmp_path),raising=False)
    assert resolve_profile('cvpr-2027-review')['template']=='cvpr'
    (tmp_path/'assets/latex/cvpr2027/cvpr.sty').write_text('changed',encoding='utf8')
    with pytest.raises(ValueError,match='style'):resolve_profile('cvpr-2027-review')
