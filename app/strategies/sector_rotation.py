def qualifies(features, settings):
    return ("Breakout" in features["setups"] and features["rank_improvement"] > 0 and
            features["improving_sector"] and features["stock_sector_rs20"] > settings.minimum_relative_strength)
