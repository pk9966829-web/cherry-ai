package com.vosi.companion

import android.view.View
import android.view.ViewGroup
import android.widget.TextView
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class MainActivitySmokeTest {
    @Test
    fun activityLaunchesAndRendersCoreCompanionSections() {
        ActivityScenario.launch(MainActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                val root = activity.findViewById<ViewGroup>(android.R.id.content)

                fun visibleTexts(view: View): List<String> = when (view) {
                    is TextView -> listOf(view.text?.toString().orEmpty())
                    is ViewGroup -> (0 until view.childCount).flatMap { visibleTexts(view.getChildAt(it)) }
                    else -> emptyList()
                }

                val texts = visibleTexts(root)
                assertTrue("Companion title must render", texts.contains("CHERRY AI Companion"))
                assertTrue("Screen-understanding section must render", texts.contains("ANDROID SCREEN UNDERSTANDING"))
                assertTrue("App-control section must render", texts.contains("ANDROID APP CONTROL"))
            }
        }
    }
}
