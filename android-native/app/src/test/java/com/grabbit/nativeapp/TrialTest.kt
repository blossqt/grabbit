package com.grabbit.nativeapp

import com.grabbit.nativeapp.ui.newerTrial
import com.grabbit.nativeapp.ui.availableApk
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class TrialTest {
    @Test fun ignoresExpiredAndEmulatorBuilds() {
        val json = """{"artifacts":[{"name":"grabbit-native-arm64-v8a","expired":false}]}"""
        assertEquals(true, availableApk(json))
        assertEquals(false, availableApk(json.replace("false", "true")))
        assertEquals(false, availableApk(json.replace("arm64-v8a", "x86_64")))
    }

    @Test fun offersOnlyANewerSuccessfulTrial() {
        val json = """{"workflow_runs":[{"head_branch":"claude/project-thread-3rdpe4",
            "id":123,"run_number":42,"conclusion":"success"}]}"""
        assertEquals(123L, newerTrial(json, 41))
        assertNull(newerTrial(json, 42))
        assertNull(newerTrial(json.replace("success", "failure"), 41))
        assertNull(newerTrial(json.replace("claude/", "other/"), 41))
        assertNull(newerTrial("""{"workflow_runs":[]}""", 41))
    }
}
