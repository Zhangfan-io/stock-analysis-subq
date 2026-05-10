"""手动测试 akshare 若干接口是否可用。

与 ``app.services.stock_think_info_fetcher`` / ``market_service`` 中**实际使用**的接口对齐。
改生产代码中的 akshare 调用前，请先更新并运行本脚本验证。

**请勿**在未同步更新业务代码与本文注释的情况下，随意更换下方函数名或参数约定。
"""
import akshare as ak


def main() -> None:
    # ak.stock_financial_analysis_indicator — 财务；symbol 6 位
    try:
        df1 = ak.stock_financial_analysis_indicator(symbol="000001", start_year="2020")
        print("stock_financial_analysis_indicator empty:", df1.empty)
    except Exception as e:
        print("stock_financial_analysis_indicator 失败:", e)

    # ak.stock_gdfx_top_10_em — 十大股东；symbol 常需 sh/sz 前缀，date=报告期 YYYYMMDD
    try:
        df2 = ak.stock_gdfx_top_10_em(symbol="sh688686", date="20210630")
        print("stock_gdfx_top_10_em shape:", df2.shape, "empty:", df2.empty)
        if not df2.empty:
            print(df2.head(3))
    except Exception as e:
        print("stock_gdfx_top_10_em 失败:", e)

    # ak.stock_cyq_em — 筹码；生产环境用 adjust=qfq 与 fetcher 一致
    try:
        df_cyq = ak.stock_cyq_em(symbol="000001", adjust="")
        print("stock_cyq_em(000001, adjust='') shape:", df_cyq.shape, "empty:", df_cyq.empty)
        if not df_cyq.empty:
            print(df_cyq.head(3))
    except Exception as e:
        print("stock_cyq_em 失败:", e)

    try:
        df_cyq2 = ak.stock_cyq_em(symbol="601058", adjust="qfq")
        print("stock_cyq_em(601058, qfq) shape:", df_cyq2.shape, "empty:", df_cyq2.empty)
    except Exception as e:
        print("stock_cyq_em(601058) 失败:", e)

    # ak.stock_value_em — 日频估值/收盘；生产用 6 位 symbol
    try:
        df3 = ak.stock_value_em(symbol="300766")
        print("stock_value_em shape:", df3.shape)
        print(df3)
    except Exception as e:
        print("stock_value_em 失败:", e)


if __name__ == "__main__":
    main()
