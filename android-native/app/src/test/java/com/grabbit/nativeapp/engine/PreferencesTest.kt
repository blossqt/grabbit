package com.grabbit.nativeapp.engine

import org.json.JSONArray
import org.junit.Assert.assertEquals
import org.junit.Test

class PreferencesTest {
    @Test
    fun readsSwitchesAndChoices() {
        val list = parsePreferences(
            JSONArray(
                """
                [{"key":"wifi_only","group":"Downloads","title":"Wi-Fi only","note":"Waits for Wi-Fi.",
                  "options":[],"value":"false"},
                 {"key":"seed_ratio","group":"Torrents","title":"Stop seeding at ratio","note":"",
                  "options":[["1.0","1×"],["0.0","Always"]],"value":"1.0"}]
                """,
            ),
        )
        assertEquals(
            listOf(
                Preference("wifi_only", "Downloads", "Wi-Fi only", "Waits for Wi-Fi.", emptyList(), "false"),
                Preference(
                    "seed_ratio", "Torrents", "Stop seeding at ratio", "",
                    listOf(Option("1.0", "1×"), Option("0.0", "Always")), "1.0",
                ),
            ),
            list,
        )
    }

    @Test
    fun whatHasNoKeyIsLeftOut() {
        assertEquals(emptyList<Preference>(), parsePreferences(JSONArray("""[{"title":"x"},3,null]""")))
    }
}
