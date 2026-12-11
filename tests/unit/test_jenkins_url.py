"""``common/jenkins_url.py`` 纯函数矩阵：统一形状里 url 是唯一地址字段，拼址口径必须测透。"""

from __future__ import annotations

import pytest

from iqe_orchestrator.common.jenkins_url import (
    build_api_url,
    build_url,
    job_path_from_url,
    normalize_base,
)


@pytest.mark.unit
@pytest.mark.parametrize(
    "raw, want",
    [
        ("http://h/job/a", "http://h/job/a/"),
        ("http://h/job/a/", "http://h/job/a/"),
        (" https://h/trigger/ ", "https://h/trigger/"),
        ("HTTP://H/Job/A", "HTTP://H/Job/A/"),
    ],
)
def test_normalize_base(raw, want):
    assert normalize_base(raw) == want


@pytest.mark.unit
@pytest.mark.parametrize("bad", ["", None, "h/job/a", "ftp://h/a", "https://" + "x" * 600])
def test_normalize_base_rejects(bad):
    with pytest.raises(ValueError):
        normalize_base(bad)


@pytest.mark.unit
def test_build_url_matches_contract_concatenation():
    # 契约 §1.1：构建地址就是 {url}{build}/ 的字符串拼接
    assert (
        build_url("http://10.67.69.190:8080/job/compute/job/ROR/trigger", 2312)
        == "http://10.67.69.190:8080/job/compute/job/ROR/trigger/2312/"
    )
    assert build_api_url("http://h/trigger/", 7) == "http://h/trigger/7/api/json"
    for bad in (0, -1, True, "12", None):
        with pytest.raises(ValueError):
            build_url("http://h/a", bad)


@pytest.mark.unit
@pytest.mark.parametrize(
    "url, want",
    [
        (
            "http://10.67.69.190:8080/job/compute/job/ROR/job/wsl/job/rocr-runtime_rocdxg_develop/trigger/",
            "compute/ROR/wsl/rocr-runtime_rocdxg_develop",
        ),
        ("http://h/job/a/job/b/", "a/b"),
        ("http://h/job/a%20b/", "a b"),
        # 没有 /job/ 段的自定义路径：退到最后一个非数字、非 api/json 的段
        ("http://h/custom/trigger/", "trigger"),
        ("http://h/job/a/job/b/2312/", "a/b"),
        ("http://h/", ""),
        ("not a url", "not a url"),  # 没有路径结构时原样给回最后一段，调用方自己判断
    ],
)
def test_job_path_from_url(url, want):
    assert job_path_from_url(url) == want
