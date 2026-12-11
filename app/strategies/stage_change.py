def qualifies(features, settings):
    return ("Stage transition" in features["setups"] and
            features["rs20"] > settings.minimum_relative_strength)
