# 合成样本（Synthetic / 非真实代码 / 非真实密钥）：K9 特征②正例（conftest.py）
# 相对被扫树路径为 tests/conftest.py：文件名恰为 conftest.py（且含 tests/ 段）
# → 降为提示。
# 本文件位于 tests/fixtures/synthetic_phase0_tree/，属 gitleaks allowlist 覆盖范围。
"""合成 conftest 样例（非真实代码）"""

# 测试夹具默认值（合成，非真实密钥）
jwt_secret: str = "SyntheticConftestSampleKey0123456789abc"
