"""
FILE GUIDE — Nation GDP per capita seed values
==============================================
Approximate GDP per capita (USD, recent-year ballpark) keyed by nation
abbreviation. Used with population for the 11% socioeconomic pull in
effective baseball quality.

Missing abbrs fall back to a continent/region default.
"""

from __future__ import annotations

# Approximate GDP per capita in current USD (IMF/World Bank ballpark figures).
GDP_PER_CAPITA_BY_ABBR: dict[str, int] = {
    "AFG": 500,
    "ALB": 6800,
    "ALG": 4300,
    "ASA": 11000,
    "AND": 45000,
    "ANG": 2500,
    "AIA": 22000,
    "ATG": 18000,
    "ARG": 13000,
    "ARM": 5500,
    "ARU": 29000,
    "AUS": 65000,
    "AUT": 52000,
    "AZE": 5600,
    "BAH": 30000,
    "BHR": 27000,
    "BAN": 2700,
    "BRB": 20000,
    "BLR": 7500,
    "BEL": 50000,
    "BLZ": 6500,
    "BEN": 1400,
    "BER": 110000,
    "BHU": 3500,
    "BOL": 3500,
    "BIH": 7500,
    "BOT": 7500,
    "BRA": 9000,
    "VGB": 34000,
    "BRU": 35000,
    "BUL": 13000,
    "BFA": 900,
    "BDI": 300,
    "CAM": 1800,
    "CMR": 1700,
    "CAN": 55000,
    "CPV": 4000,
    "CAY": 85000,
    "CTA": 500,
    "CHA": 700,
    "CHI": 15000,
    "CHN": 13000,
    "TPE": 33000,  # Chinese Taipei / Taiwan
    "COL": 7000,
    "COM": 1500,
    "CGO": 2500,
    "COD": 600,
    "COK": 18000,
    "CRC": 13000,
    "CIV": 2500,
    "CRO": 18000,
    "CUB": 9500,
    "CUW": 20000,
    "CYP": 32000,
    "CZE": 27000,
    "DEN": 68000,
    "DJI": 3500,
    "DMA": 8500,
    "DOM": 9000,
    "ECU": 6500,
    "EGY": 4000,
    "ESA": 5000,
    "ENG": 46000,
    "EQG": 8000,
    "ERI": 700,
    "EST": 28000,
    "SWZ": 4000,  # Eswatini
    "ETH": 1000,
    "FAR": 55000,
    "FIJ": 5500,
    "FIN": 54000,
    "FRA": 44000,
    "GUF": 18000,
    "GAB": 8500,
    "GAM": 800,
    "GEO": 6000,
    "GER": 51000,
    "GHA": 2300,
    "GIB": 92000,
    "GRE": 22000,
    "GRL": 54000,
    "GRN": 9500,
    "GLP": 25000,
    "GUM": 35000,
    "GUA": 5000,
    "GUI": 1200,
    "GNB": 800,
    "GUY": 18000,
    "HAI": 1700,
    "HON": 2800,
    "HKG": 49000,
    "HUN": 19000,
    "ISL": 73000,
    "IND": 2500,
    "INA": 4800,
    "IRI": 4500,
    "IRQ": 5500,
    "IRL": 100000,
    "ISR": 55000,
    "ITA": 35000,
    "JAM": 5500,
    "JPN": 34000,
    "JOR": 4200,
    "KAZ": 11000,
    "KEN": 2100,
    "KIR": 1800,
    "PRK": 1300,
    "KOR": 35000,
    "KUW": 35000,
    "KGZ": 1700,
    "LAO": 2500,
    "LAT": 22000,
    "LBN": 4000,
    "LES": 1200,
    "LBR": 700,
    "LBA": 6500,
    "LIE": 180000,
    "LTU": 25000,
    "LUX": 125000,
    "MAC": 45000,
    "MAD": 500,
    "MWI": 600,
    "MAS": 12000,
    "MDV": 11000,
    "MLI": 900,
    "MLT": 34000,
    "MHL": 6500,
    "MTQ": 28000,
    "MTN": 2000,
    "MRI": 10000,
    "MEX": 11000,
    "FSM": 4000,
    "MDA": 5500,
    "MON": 87000,
    "MNG": 5000,
    "MNE": 10000,
    "MSR": 15000,
    "MAR": 3700,
    "MOZ": 500,
    "MYA": 1200,
    "NAM": 4500,
    "NRU": 12000,
    "NEP": 1400,
    "NED": 57000,
    "NCL": 35000,
    "NZL": 48000,
    "NCA": 2200,
    "NIG": 600,
    "NGA": 2200,
    "NIU": 15000,
    "NFK": 25000,
    "MKD": 7000,
    "NIR": 35000,
    "MNP": 24000,
    "NOR": 89000,
    "OMA": 21000,
    "PAK": 1600,
    "PLW": 14000,
    "PLE": 3500,
    "PAN": 17000,
    "PNG": 2700,
    "PAR": 6000,
    "PER": 7000,
    "PHI": 3800,
    "POL": 19000,
    "POR": 27000,
    "PUR": 37000,
    "QAT": 83000,
    "REU": 26000,
    "ROU": 16000,
    "RUS": 13000,
    "RWA": 1000,
    "SKN": 20000,
    "LCA": 12000,
    "VIN": 9000,
    "SAM": 4000,
    "SMR": 53000,
    "STP": 2400,
    "KSA": 27000,
    "SCO": 40000,
    "SEN": 1700,
    "SRB": 9500,
    "SEY": 17000,
    "SLE": 500,
    "SIN": 83000,
    "SVK": 22000,
    "SLO": 30000,
    "SOL": 2300,
    "SOM": 500,
    "RSA": 6500,
    "SSD": 400,
    "ESP": 30000,
    "SRI": 3500,
    "SDN": 800,
    "SUR": 5500,
    "SWE": 56000,
    "SUI": 92000,
    "SYR": 800,
    "TJK": 1200,
    "TAN": 1200,
    "THA": 7500,
    "TLS": 2000,
    "TOG": 1000,
    "TGA": 5000,
    "TRI": 16000,
    "TUN": 4000,
    "TUR": 11000,
    "TKM": 7500,
    "TCA": 25000,
    "TUV": 5500,
    "UGA": 1000,
    "UKR": 4500,
    "UAE": 50000,
    "USA": 76000,
    "URU": 20000,
    "UZB": 2500,
    "VAN": 3200,
    "VAT": 20000,
    "VEN": 3500,
    "VIE": 4300,
    "ISV": 38000,
    "WAL": 35000,
    "YEM": 700,
    "ZAM": 1300,
    "ZIM": 1700,
    # Game-specific / alternate abbreviations
    "TMP": 2000,  # East Timor / Timor-Leste
    "SLV": 5000,  # El Salvador
    "FRO": 55000,  # Faroe Islands
    "IDN": 4800,  # Indonesia
    "IRN": 4500,  # Iran
    "LVA": 22000,  # Latvia
    "LIB": 4000,  # Lebanon
    "LBY": 6500,  # Libya
    "MAY": 12000,  # Mayotte
    "MGL": 5000,  # Mongolia
    "ANT": 18000,  # Netherlands Antilles (legacy)
    "ZAN": 2800,  # Zanzibar
    "SVA": 70000,  # Svalbard
    "CAT": 35000,  # Catalonia
    "KUR": 5500,  # Kurdistan
    "HAW": 65000,  # Hawai'i
    "BOE": 27000,  # Bonaire
    "SAB": 26000,  # Saba
    "EUX": 24000,  # Sint Eustatius
    "PMR": 4500,  # Transnistria
    "MAO": 42000,  # Māori
    "PAL": 3500,  # Palestine
    "ROM": 16000,  # Romania
    "SPM": 28000,  # Saint-Pierre & Miquelon
    "SER": 9500,  # Serbia
    "SVN": 30000,  # Slovenia
    "SUD": 800,  # Sudan
    "ESW": 4000,  # Eswatini
    "TAH": 22000,  # Tahiti / French Polynesia
    "VIR": 38000,  # US Virgin Islands
    "WFI": 13000,  # Wallis & Futuna
    "WSH": 2500,  # Western Sahara
    "PAU": 14000,  # Palau
    "MIS": 6500,  # Marshall Islands
    "MIC": 4000,  # Micronesia
    "VCY": 20000,  # Vatican City
    "NAU": 12000,  # Nauru
    "NMI": 24000,  # Northern Marianas
    "KSV": 5500,  # Kosovo
    "CUR": 20000,  # Curaçao
    "SIM": 35000,  # Sint Maarten
    "SSU": 400,  # South Sudan
    "GBR": 92000,  # Gibraltar (game abbr)
    "MST": 15000,  # Montserrat
    "TCI": 25000,  # Turks & Caicos
    "MCU": 45000,  # Macau
    "RPN": 18000,  # Rapa Nui
    "AZR": 22000,  # Azores
    "MDR": 22000,  # Madeira
    "FLK": 45000,  # Falkland Islands
    "STB": 45000,  # Saint-Barthélemy
    "STM": 25000,  # Saint-Martin
    "GSY": 70000,  # Guernsey
    "JSY": 65000,  # Jersey
    "IOM": 85000,  # Isle of Man
    "ALD": 45000,  # Åland
    "STH": 8000,  # St. Helena
    "TOK": 7000,  # Tokelau
    "TIB": 5000,  # Tibet
    "FNS": 45000,  # First Nations (Canada proxy)
    "SML": 600,  # Somaliland
}

# Fallback GDP/capita by geography.xml continent name when abbr is unknown.
CONTINENT_DEFAULT_GDP_PC: dict[str, int] = {
    "Africa": 2200,
    "Asia": 8000,
    "Europe": 28000,
    "North America": 18000,
    "South America": 8000,
    "Oceania": 12000,
    "World": 5000,
}


def resolve_gdp_per_capita(
    *,
    abbreviation: str | None,
    continent: str | None = None,
    default: int = 5000,
) -> int:
    """Look up GDP per capita by nation abbr, then continent default."""
    abbr = (abbreviation or "").upper().strip()
    if abbr in GDP_PER_CAPITA_BY_ABBR:
        return int(GDP_PER_CAPITA_BY_ABBR[abbr])
    if continent and continent in CONTINENT_DEFAULT_GDP_PC:
        return int(CONTINENT_DEFAULT_GDP_PC[continent])
    return int(default)
