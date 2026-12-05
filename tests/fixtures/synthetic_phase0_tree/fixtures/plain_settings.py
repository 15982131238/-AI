# 合成样本（Synthetic / 非真实代码 / 非真实密钥）：特征③负例
# 相对被扫树路径为 fixtures/plain_settings.py：虽位于 fixtures/ 目录段下，
# 但文件名不含 mock / fixture，K9 特征③不命中；文件名也非 test_*/conftest.py，
# 目录段亦无 tests/test —— 必须保持高危（防止"fixtures/ 段一票降级"的过宽实现）。
# 本文件位于 tests/fixtures/synthetic_phase0_tree/，属 gitleaks allowlist 覆盖范围。
"""合成 fixtures 路径非夹具命名样例（非真实代码）"""


class PlainSettings:
    # K9 负例对照：fixtures/ 段下但命名不含 mock/fixture，不降级
    jwt_secret: str = "SyntheticPlainSampleKey0123456789abcdefgh"
