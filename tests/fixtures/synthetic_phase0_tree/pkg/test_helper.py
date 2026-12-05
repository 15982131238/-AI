# 合成样本（Synthetic / 非真实代码 / 非真实密钥）：K9 特征②正例（test_*.py）
# 相对被扫树路径为 pkg/test_helper.py：文件名以 test_ 开头 → 降为提示。
# 本文件位于 tests/fixtures/synthetic_phase0_tree/，属 gitleaks allowlist 覆盖范围。
"""合成测试辅助样例（非真实代码）"""

# 测试专用默认值（合成，非真实密钥；无引号键赋值形态，确保扫描规则可命中）
jwt_secret: str = "SyntheticTestHelperSampleKey01234567890123"
