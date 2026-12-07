# 合成样本（Synthetic / 非真实代码 / 非真实密钥）：K9 特征③正例
# 相对被扫树路径为 fixtures/mock_services.py：位于 fixtures/ 目录段下且
# 文件名含 mock —— 降为提示（reason=test_fixture_default），保留原命中位置。
# 本文件位于 tests/fixtures/synthetic_phase0_tree/，属 gitleaks allowlist 覆盖范围。
"""合成测试夹具工厂样例（非真实代码）"""


def create_mock_settings(jwt_secret: str = "SyntheticMockSampleKey0123456789abcd"):
    return {"jwt_secret": jwt_secret}
