def qualifies(features, settings):
    return bool(features["setups"].intersection({"Breakout", "Trend continuation"}) and
                features["sector_rs20"] > settings.minimum_relative_strength and
                features["stock_sector_rs20"] > 0 and features["sector_momentum"] > 0 and
                features["above_ma"])
