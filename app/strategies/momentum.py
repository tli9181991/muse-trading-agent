def qualifies(features, settings):
    return ("Breakout" in features["setups"] and features["consolidating"] and
            features["momentum_6_1"] > settings.minimum_momentum and
            features["rs20"] > settings.minimum_relative_strength)
