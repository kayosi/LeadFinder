"""Static reference data for the UI (suggestions only - any free text is accepted)."""

# Industry -> suggested categories. Industry is a grouping label stored with the search.
INDUSTRIES = {
    "Home services": ["roofing contractor", "plumber", "electrician", "HVAC contractor", "landscaper",
                      "house painter", "cleaning service", "pest control", "locksmith", "handyman"],
    "Automotive": ["auto mechanic", "towing service", "car wash", "tire shop", "auto body shop"],
    "Beauty & wellness": ["barber shop", "hair salon", "nail salon", "spa", "gym", "yoga studio"],
    "Food & hospitality": ["restaurant", "cafe", "bakery", "caterer", "hotel", "bar"],
    "Health": ["dentist", "chiropractor", "physiotherapist", "veterinarian", "optician"],
    "Professional services": ["accountant", "lawyer", "real estate agent", "insurance agency",
                              "photographer", "architect"],
    "Education & childcare": ["driving school", "daycare", "tutoring service", "music school"],
}

# name -> ISO 3166-1 alpha-2. Used for regionCode biasing; "Other" lets users type any code.
COUNTRIES = {
    "United States": "US", "Canada": "CA", "United Kingdom": "GB", "Ireland": "IE", "Australia": "AU",
    "New Zealand": "NZ", "South Africa": "ZA", "Kenya": "KE", "Nigeria": "NG", "Ghana": "GH",
    "Uganda": "UG", "Tanzania": "TZ", "Rwanda": "RW", "Ethiopia": "ET", "Egypt": "EG", "Morocco": "MA",
    "India": "IN", "Pakistan": "PK", "Bangladesh": "BD", "Sri Lanka": "LK", "Philippines": "PH",
    "Indonesia": "ID", "Malaysia": "MY", "Singapore": "SG", "Thailand": "TH", "Vietnam": "VN",
    "Japan": "JP", "South Korea": "KR", "China": "CN", "Hong Kong": "HK", "United Arab Emirates": "AE",
    "Saudi Arabia": "SA", "Turkey": "TR", "Israel": "IL", "Germany": "DE", "France": "FR", "Spain": "ES",
    "Portugal": "PT", "Italy": "IT", "Netherlands": "NL", "Belgium": "BE", "Switzerland": "CH",
    "Austria": "AT", "Sweden": "SE", "Norway": "NO", "Denmark": "DK", "Finland": "FI", "Poland": "PL",
    "Czechia": "CZ", "Greece": "GR", "Romania": "RO", "Ukraine": "UA", "Mexico": "MX", "Brazil": "BR",
    "Argentina": "AR", "Chile": "CL", "Colombia": "CO", "Peru": "PE",
}

LEAD_STATUS_COLORS = {
    "new": "slate", "called - no answer": "amber", "called - not interested": "red",
    "interested": "blue", "meeting booked": "violet", "won": "green", "lost": "gray",
}
