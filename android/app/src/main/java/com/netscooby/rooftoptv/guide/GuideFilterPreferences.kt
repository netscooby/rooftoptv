package com.netscooby.rooftoptv.guide

import android.content.SharedPreferences

/** Device-local guide choice, shared by the TV, phone and legacy guides. */
internal class GuideFilterPreferences(private val prefs: SharedPreferences) {
    fun read() = GuideFilter.saved(prefs.getString("guideFilter", null))

    fun save(filter: GuideFilter) {
        prefs.edit().putString("guideFilter", filter.name).apply()
    }
}
