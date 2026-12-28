package com.vosi.companion

import android.os.Handler
import android.os.Looper
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.ArrowBack
import androidx.compose.material.icons.outlined.DeleteOutline
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

private data class PersonalMemoryItem(
    val id: Int,
    val category: String,
    val content: String
)

@Composable
internal fun PersonalMemoryManagerScreen(
    backendUrl: String,
    accountToken: String?,
    onClose: () -> Unit
) {
    var enabled by remember { mutableStateOf(false) }
    var memories by remember { mutableStateOf<List<PersonalMemoryItem>>(emptyList()) }
    var content by remember { mutableStateOf("") }
    var loading by remember { mutableStateOf(true) }
    var busy by remember { mutableStateOf(false) }
    var status by remember { mutableStateOf("Loading your private memory…") }

    fun refresh() {
        if (accountToken.isNullOrBlank()) {
            loading = false
            status = "Sign in to your CHERRY AI account to manage personal memory."
            return
        }
        loading = true
        thread {
            try {
                val response = personalMemoryRequest(backendUrl, "/personal-memory", "GET", accountToken)
                val settings = response.optJSONObject("settings")
                val array = response.optJSONArray("memories") ?: JSONArray()
                val loaded = (0 until array.length()).mapNotNull { index ->
                    val item = array.optJSONObject(index) ?: return@mapNotNull null
                    PersonalMemoryItem(
                        item.optInt("id"),
                        item.optString("category", "other"),
                        item.optString("content")
                    )
                }
                Handler(Looper.getMainLooper()).post {
                    enabled = settings?.optBoolean("enabled", false) ?: false
                    memories = loaded
                    loading = false
                    status = if (loaded.isEmpty()) "No saved memories yet." else "Your memories are private to your CHERRY AI account."
                }
            } catch (error: Exception) {
                Handler(Looper.getMainLooper()).post {
                    loading = false
                    status = error.message ?: "Could not load personal memory."
                }
            }
        }
    }

    LaunchedEffect(backendUrl, accountToken) { refresh() }

    Surface(Modifier.fillMaxSize(), color = Color(0xFF0B0B0F)) {
        Column(
            Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().padding(18.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = onClose) {
                    Icon(Icons.Outlined.ArrowBack, "Back", tint = Color.White)
                }
                Column(Modifier.weight(1f)) {
                    Text("Personal Memory", color = Color.White, fontSize = 20.sp, fontWeight = FontWeight.Bold)
                    Text("Your preferences and useful context", color = Color(0xFF9BA5BC), fontSize = 11.sp)
                }
            }

            Surface(
                color = Color(0xFF17131D),
                shape = RoundedCornerShape(18.dp),
                border = androidx.compose.foundation.BorderStroke(1.dp, Color(0x334E5E9B))
            ) {
                Column(Modifier.fillMaxWidth().padding(15.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text("Allow CHERRY AI to remember", color = Color.White, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                            Text("When off, saved memories are not recalled and new facts are not automatically saved.", color = Color(0xFF9BA5BC), fontSize = 11.sp, lineHeight = 16.sp)
                        }
                        Switch(
                            checked = enabled,
                            enabled = !busy && !accountToken.isNullOrBlank(),
                            onCheckedChange = { next ->
                                val token = accountToken ?: return@Switch
                                busy = true
                                thread {
                                    try {
                                        personalMemoryRequest(
                                            backendUrl, "/personal-memory/settings", "PUT", token,
                                            JSONObject().put("enabled", next)
                                        )
                                        Handler(Looper.getMainLooper()).post {
                                            enabled = next
                                            busy = false
                                            status = if (next) "Memory is enabled on your account." else "Memory is disabled. Saved items were kept."
                                        }
                                    } catch (error: Exception) {
                                        Handler(Looper.getMainLooper()).post {
                                            busy = false
                                            status = error.message ?: "Could not update memory settings."
                                        }
                                    }
                                }
                            }
                        )
                    }
                }
            }

            Text("ADD A MEMORY", color = Color(0xFFFF70C5), fontSize = 10.sp, fontWeight = FontWeight.Bold, letterSpacing = 1.sp)
            OutlinedTextField(
                value = content,
                onValueChange = { if (it.length <= 300) content = it },
                modifier = Modifier.fillMaxWidth(),
                placeholder = { Text("Example: I prefer concise explanations") },
                enabled = !busy && !accountToken.isNullOrBlank(),
                minLines = 2,
                maxLines = 3,
                colors = OutlinedTextFieldDefaults.colors(
                    focusedBorderColor = Color(0xFFFF70C5),
                    unfocusedBorderColor = Color(0x443D3444),
                    focusedTextColor = Color.White,
                    unfocusedTextColor = Color.White,
                    cursorColor = Color(0xFFFF70C5)
                )
            )
            Button(
                onClick = {
                    val token = accountToken ?: return@Button
                    val value = content.trim()
                    if (value.length < 3 || busy) return@Button
                    busy = true
                    thread {
                        try {
                            personalMemoryRequest(
                                backendUrl, "/personal-memory", "POST", token,
                                JSONObject().put("category", "other").put("content", value)
                            )
                            Handler(Looper.getMainLooper()).post {
                                content = ""
                                busy = false
                                status = "Memory saved to your account."
                                refresh()
                            }
                        } catch (error: Exception) {
                            Handler(Looper.getMainLooper()).post {
                                busy = false
                                status = error.message ?: "Could not save this memory."
                            }
                        }
                    }
                },
                enabled = !busy && !accountToken.isNullOrBlank() && content.trim().length >= 3,
                modifier = Modifier.fillMaxWidth(),
                colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF8C3678))
            ) { Text("Save memory") }

            Text(status, color = Color(0xFF9BA5BC), fontSize = 11.sp)
            Text("SAVED MEMORIES", color = Color(0xFFFF70C5), fontSize = 10.sp, fontWeight = FontWeight.Bold, letterSpacing = 1.sp)
            if (loading) {
                CircularProgressIndicator(color = Color(0xFFFF70C5), modifier = Modifier.size(24.dp))
            } else {
                LazyColumn(
                    modifier = Modifier.weight(1f).fillMaxWidth(),
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    items(memories, key = { it.id }) { memory ->
                        Surface(
                            color = Color(0xFF17131D),
                            shape = RoundedCornerShape(15.dp),
                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0x22FFFFFF))
                        ) {
                            Row(
                                Modifier.fillMaxWidth().padding(12.dp),
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Column(Modifier.weight(1f)) {
                                    Text(memory.category.uppercase(), color = Color(0xFFFF70C5), fontSize = 9.sp, fontWeight = FontWeight.Bold)
                                    Text(memory.content, color = Color.White, fontSize = 12.sp, lineHeight = 17.sp)
                                }
                                IconButton(
                                    enabled = !busy,
                                    onClick = {
                                        val token = accountToken ?: return@IconButton
                                        busy = true
                                        thread {
                                            try {
                                                personalMemoryRequest(backendUrl, "/personal-memory/${memory.id}", "DELETE", token)
                                                Handler(Looper.getMainLooper()).post {
                                                    memories = memories.filterNot { it.id == memory.id }
                                                    busy = false
                                                    status = "Memory deleted from your account."
                                                }
                                            } catch (error: Exception) {
                                                Handler(Looper.getMainLooper()).post {
                                                    busy = false
                                                    status = error.message ?: "Could not delete this memory."
                                                }
                                            }
                                        }
                                    }
                                ) {
                                    Icon(Icons.Outlined.DeleteOutline, "Delete memory", tint = Color(0xFFFF9BBE))
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

private fun personalMemoryRequest(
    base: String,
    path: String,
    method: String,
    token: String,
    body: JSONObject? = null
): JSONObject {
    val connection = (URL(base.trimEnd('/') + path).openConnection() as HttpURLConnection).apply {
        requestMethod = method
        connectTimeout = 10000
        readTimeout = 15000
        setRequestProperty("Authorization", "Bearer $token")
        setRequestProperty("Accept", "application/json")
        if (body != null) {
            doOutput = true
            setRequestProperty("Content-Type", "application/json")
        }
    }
    try {
        if (body != null) connection.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
        val code = connection.responseCode
        val stream = if (code in 200..299) connection.inputStream else connection.errorStream
        val raw = stream?.bufferedReader()?.use { it.readText() }.orEmpty()
        val result = if (raw.isBlank()) JSONObject() else JSONObject(raw)
        if (code !in 200..299) throw IllegalStateException(result.optString("detail", "Memory request failed (HTTP $code)."))
        return result
    } finally {
        connection.disconnect()
    }
}
