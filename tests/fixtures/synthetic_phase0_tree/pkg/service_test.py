# 合成样本（Synthetic / 非真实代码 / 非真实密钥）：K9 特征②正例（*_test.py）
# 相对被扫树路径为 pkg/service_test.py：文件名以 _test.py 结尾 → 降为提示。
# 本文件位于 tests/fixtures/synthetic_phase0_tree/，属 gitleaks allowlist 覆盖范围。
"""合成服务测试样例（非真实代码）"""

# 测试专用默认值（合成，非真实密钥）
jwt_secret: str = "SyntheticServiceTestSampleKey0123456789"
