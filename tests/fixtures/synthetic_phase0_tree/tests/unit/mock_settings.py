# 合成样本（Synthetic / 非真实代码 / 非真实密钥）：K9 特征①正例（tests/ 目录段）
# 相对被扫树路径为 tests/unit/mock_settings.py：目录段含 tests（与上游基座
# test/fixtures/mock_services.py 同构）→ 降为提示。
# 本文件位于 tests/fixtures/synthetic_phase0_tree/，属 gitleaks allowlist 覆盖范围。
"""合成单测夹具样例（非真实代码）"""


def create_mock_settings(jwt_secret: str = "SyntheticUnitMockSampleKey0123456789"):
    return {"jwt_secret": jwt_secret}
