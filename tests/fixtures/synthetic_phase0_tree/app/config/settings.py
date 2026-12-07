# 合成样本（Synthetic / 非真实代码 / 非真实密钥）：非测试路径正例
# 相对被扫树路径为 app/config/settings.py（无 tests/test 段、文件名非测试形态、
# 不在 fixtures/ 段下），K9 不得降级 —— 必须保持高危，--strict 时退出 2。
# 本文件位于 tests/fixtures/synthetic_phase0_tree/，属 gitleaks allowlist 覆盖范围。
"""合成生产路径配置样例（非真实代码）"""


class Settings:
    # K9 正例对照：非测试路径的硬编码默认值保持高危
    jwt_secret: str = "SyntheticProductionSampleKey0123456789abcdef"


def get_settings() -> Settings:
    return Settings()
