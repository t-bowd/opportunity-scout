"""
The tradeable universe and its sector map — one source of truth.

The backtests (run_stock_strategy_test.py, run_momentum_sweep.py) and the live
rebalance both import from here. If the live universe drifts from the tested one
the backtest stops describing what we actually run, which is the quiet way a
validated strategy turns into an unvalidated one.

Large and mid-cap US names with history back to 2010. It deliberately includes
chronic underperformers and broken former giants (GE, INTC, WBA, PARA, F, M,
GPS, NOK, LUMN, BBY) so the list is not simply a roll-call of things that
obviously worked — though it cannot fix survivorship entirely, since companies
that actually went bankrupt are absent by construction. See the note in
run_stock_strategy_test.py.
"""

UNIVERSE: list[str] = """
AAPL MSFT AMZN GOOGL META NVDA TSLA BRK-B JPM V JNJ WMT PG MA UNH HD BAC XOM
CVX ABBV PFE KO PEP COST MRK TMO AVGO CSCO ACN MCD ABT CRM DHR ADBE LIN NKE
TXN NEE PM UNP MS RTX LOW INTC HON QCOM AMD IBM GS CAT BA SBUX DE AXP BKNG
GILD ADP MDLZ TJX VRTX ISRG REGN CB ZTS MMC SYK BDX CI SO DUK PLD APD SHW
ITW EMR ETN NSC FDX GM F DAL UAL AAL CCL RCL MAR HLT YUM CMG DRI
T VZ CMCSA DIS NFLX PARA WBD EA TTWO ROKU SNAP PINS UBER LYFT ABNB DASH
ORCL SAP NOW PANW CRWD ZS DDOG NET SNOW MDB TEAM WDAY VEEV OKTA TWLO ZM DOCU
MU AMAT LRCX KLAC ADI MRVL ON SWKS QRVO TER ENPH FSLR PLUG
WFC C USB PNC TFC SCHW BLK SPGI ICE CME COF DFS SYF ALLY
CVS WBA MCK COR HCA ELV HUM CNC DVA UHS
NOC LMT GD LHX TDG HWM TXT
XEL AEP D EXC SRE PEG ED WEC ES
CL KMB GIS K HSY SJM CAG CPB TAP STZ KHC
TGT DG DLTR ROST BURL GPS M JWN KSS BBY ULTA LULU
NUE STLD X CLF FCX NEM AA MOS CF
OXY COP SLB HAL DVN EOG PSX VLO MPC KMI WMB
LUMN NOK ERIC HPQ HPE DELL WDC STX NTAP JNPR
""".split()

# Coarse sectors — only precise enough to stop the portfolio becoming five of the
# same trade. The December 2026 ranking put MU, DELL, STX, WDC and HPE in the top
# ten: five names, one bet on memory and storage. That is what the cap exists for.
_GROUPS: dict[str, str] = {
    "tech": "ORCL SAP NOW ZS DDOG NET SNOW MDB TEAM WDAY VEEV OKTA TWLO ZM DOCU "
            "ADBE CRM ACN IBM CSCO TXN QCOM INTC HPQ HPE DELL WDC STX NTAP JNPR "
            "NOK ERIC MU AMAT LRCX KLAC ADI MRVL ON SWKS QRVO TER V MA AAPL MSFT "
            "NVDA AVGO AMD PANW CRWD LUMN",
    "comms": "T VZ CMCSA DIS PARA WBD EA TTWO ROKU SNAP PINS NFLX GOOGL META",
    "consumer": "WMT PG COST KO PEP MCD NKE SBUX MDLZ TJX YUM CMG DRI TGT DG "
                "DLTR ROST BURL GPS M JWN KSS BBY ULTA LULU CL KMB GIS K HSY SJM "
                "CAG CPB TAP STZ KHC HD LOW BKNG MAR HLT CCL RCL UBER LYFT ABNB "
                "DASH AMZN TSLA PM",
    "financial": "JPM BAC MS GS WFC C USB PNC TFC SCHW BLK SPGI ICE CME COF DFS "
                 "SYF ALLY AXP CB MMC BRK-B",
    "health": "JNJ UNH ABBV PFE MRK TMO ABT DHR GILD VRTX ISRG REGN ZTS SYK BDX "
              "CI CVS WBA MCK COR HCA ELV HUM CNC DVA UHS",
    "energy": "XOM CVX OXY COP SLB HAL DVN EOG PSX VLO MPC KMI WMB",
    "industrial": "RTX HON CAT BA DE UNP NSC FDX GM F DAL UAL AAL ITW EMR ETN "
                  "NOC LMT GD LHX TDG HWM TXT ADP",
    "materials": "LIN APD SHW NUE STLD X CLF FCX NEM AA MOS CF",
    "utility": "NEE SO DUK XEL AEP D EXC SRE PEG ED WEC ES PLD",
    "clean": "ENPH FSLR PLUG",
}

SECTORS: dict[str, str] = {
    t: sector for sector, names in _GROUPS.items() for t in names.split()
}


def sector_of(ticker: str) -> str:
    """An unmapped ticker gets its own bucket rather than sharing one.

    Returning a shared "other" would let several unmapped names fill the
    portfolio as if they were diversified, which is the exact failure the cap
    exists to prevent. Its own bucket fails safe: at worst the cap does nothing
    for that name.
    """
    return SECTORS.get(ticker) or f"unmapped:{ticker}"


def unmapped() -> list[str]:
    """Universe members with no sector. Should be empty; surfaced by the smoke."""
    return sorted(t for t in UNIVERSE if t not in SECTORS)
