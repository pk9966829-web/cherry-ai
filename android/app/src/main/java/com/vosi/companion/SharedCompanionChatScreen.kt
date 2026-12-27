package com.vosi.companion

import android.content.Context
import android.os.Handler
import android.os.Looper
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

private val ChatInk = Color(0xFF0B0B0F)
private val ChatPanel = Color(0xB9151119)
private val ChatAccent = Color(0xFFFF70C5)
private val ChatMuted = Color(0xFF9BA5BC)

private data class PendingApproval(
    val taskId: String,
    val stepId: String,
    val digest: String,
    val title: String,
    val goal: String,
)

private data class CompanionChatMessage(
    val text: String,
    val fromUser: Boolean,
    val approvalSteps: List<String> = emptyList(),
)

@Composable
fun SharedCompanionChatScreen(initialDraft: String = "") {
    val context = LocalContext.current
    var messages by remember {
        mutableStateOf(
            listOf(CompanionChatMessage("Hi, I'm CHERRY AI. Your conversations can continue across your paired devices.", false))
        )
    }
    var draft by remember { mutableStateOf(initialDraft) }
    var busy by remember { mutableStateOf(false) }
    var status by remember { mutableStateOf("Connecting to your paired CHERRY AI phone…") }
    var paired by remember { mutableStateOf(false) }
    var pendingApprovals by remember { mutableStateOf(listOf<PendingApproval>()) }
    var approvalReload by remember { mutableIntStateOf(0) }
    var decidingKey by remember { mutableStateOf<String?>(null) }
    val listState = rememberLazyListState()

    LaunchedEffect(Unit) {
        val credential = DeviceCredentialStore.load(context)
        val accountToken = AccountSessionStore.load()
        if (credential == null) {
            status = "Pair this phone with CHERRY AI in the device workspace to start shared chat."
        } else if (accountToken.isNullOrBlank()) {
            status = "Sign in to your CHERRY AI account in Profile to use private shared chat."
        } else {
            status = "Loading your private shared conversation…"
            paired = true
            thread {
                try {
                    val history = companionChatRequest(
                        credential.getString("backend_url"),
                        "/companion/chat/history?limit=50",
                        "GET",
                        credential.getString("device_token"),
                        accountToken = accountToken
                    )
                    val restored = mutableListOf<CompanionChatMessage>()
                    val interactions = history.optJSONArray("interactions")
                    if (interactions != null) {
                        for (index in 0 until interactions.length()) {
                            val turn = interactions.optJSONObject(index) ?: continue
                            val question = turn.optString("question").trim()
                            val answer = turn.optString("answer").trim()
                            if (question.isNotEmpty()) restored.add(CompanionChatMessage(question, true))
                            if (answer.isNotEmpty()) restored.add(CompanionChatMessage(answer, false))
                        }
                    }
                    Handler(Looper.getMainLooper()).post {
                        if (restored.isNotEmpty()) messages = restored
                        status = "Shared chat is ready."
                    }
                } catch (error: Exception) {
                    Handler(Looper.getMainLooper()).post {
                        status = error.message ?: "Couldn't load shared chat. Check the phone pairing and backend."
                    }
                }
            }
        }
    }

    LaunchedEffect(paired, approvalReload) {
        if (!paired) return@LaunchedEffect
        val credential = DeviceCredentialStore.load(context) ?: return@LaunchedEffect
        val accountToken = AccountSessionStore.load() ?: return@LaunchedEffect
        thread {
            try {
                val listed = companionChatRequest(
                    credential.getString("backend_url"),
                    "/agent/tasks/pending-approvals",
                    "GET",
                    credential.getString("device_token"),
                    accountToken = accountToken
                )
                val next = parsePendingApprovals(listed)
                Handler(Looper.getMainLooper()).post { pendingApprovals = next }
            } catch (_: Exception) {
            }
        }
    }

    LaunchedEffect(paired) {
        if (!paired) return@LaunchedEffect
        while (true) {
            delay(8000)
            approvalReload += 1
        }
    }

    LaunchedEffect(messages.size) {
        if (messages.isNotEmpty()) listState.animateScrollToItem(messages.lastIndex)
    }

    Column(
        Modifier.fillMaxSize().background(Color.Transparent).padding(horizontal = 18.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp)
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Box(
                Modifier.size(48.dp).background(
                    Brush.radialGradient(listOf(Color(0xFFFF3FB4), Color(0xFF8A35B8), ChatPanel)),
                    RoundedCornerShape(50)
                ),
                contentAlignment = Alignment.Center
            ) {
                Icon(Icons.Outlined.AllInclusive, null, tint = Color.White, modifier = Modifier.size(29.dp))
            }
            Column {
                Text("CHERRY AI", fontSize = 20.sp, fontWeight = FontWeight.Bold, color = Color.White, letterSpacing = 1.sp)
                Text("Your conversation", color = ChatMuted, fontSize = 11.sp)
            }
        }

        LazyColumn(
            modifier = Modifier.weight(1f).fillMaxWidth(),
            state = listState,
            contentPadding = PaddingValues(vertical = 10.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            items(messages) { message ->
                Row(
                    Modifier.fillMaxWidth(),
                    horizontalArrangement = if (message.fromUser) Arrangement.End else Arrangement.Start
                ) {
                    Surface(
                        color = if (message.fromUser) Color(0xB95D2B57) else ChatPanel,
                        shape = RoundedCornerShape(
                            topStart = 18.dp, topEnd = 18.dp,
                            bottomStart = if (message.fromUser) 18.dp else 5.dp,
                            bottomEnd = if (message.fromUser) 5.dp else 18.dp
                        ),
                        modifier = Modifier.widthIn(max = 320.dp)
                    ) {
                        Column(Modifier.padding(horizontal = 15.dp, vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(message.text, color = Color.White, fontSize = 14.sp, lineHeight = 20.sp)
                            if (message.approvalSteps.isNotEmpty()) {
                                Text("Queued for approval", color = ChatAccent, fontSize = 12.sp, fontWeight = FontWeight.Bold)
                                message.approvalSteps.forEach { step ->
                                    Text("• $step", color = Color.White, fontSize = 13.sp)
                                }
                                Text("Confirm it in the card below. It stays there if you leave this chat, and the next step appears when it is ready.", color = ChatMuted, fontSize = 11.sp)
                            }
                        }
                    }
                }
            }
        }

        if (pendingApprovals.isNotEmpty()) {
            Surface(color = ChatPanel, shape = RoundedCornerShape(16.dp), modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(horizontal = 14.dp, vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("Waiting for your approval", color = ChatAccent, fontSize = 13.sp, fontWeight = FontWeight.Bold)
                    Text("Nothing runs until you approve the next step. This list stays after you leave the chat.", color = ChatMuted, fontSize = 11.sp)
                    pendingApprovals.forEach { item ->
                        val key = item.taskId + ":" + item.stepId
                        Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                            if (item.goal.isNotBlank()) Text(item.goal, color = Color.White, fontSize = 13.sp)
                            Text(item.title, color = ChatMuted, fontSize = 12.sp)
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                TextButton(
                                    onClick = {
                                        decidingKey = key
                                        submitPendingApproval(context, item, approve = true) { note ->
                                            status = note
                                            decidingKey = null
                                            approvalReload += 1
                                        }
                                    },
                                    enabled = decidingKey == null
                                ) { Text("Approve") }
                                TextButton(
                                    onClick = {
                                        decidingKey = key
                                        submitPendingApproval(context, item, approve = false) { note ->
                                            status = note
                                            decidingKey = null
                                            approvalReload += 1
                                        }
                                    },
                                    enabled = decidingKey == null
                                ) { Text("Reject") }
                            }
                        }
                    }
                }
            }
        }

        Text(status, color = ChatMuted, fontSize = 11.sp)

        Row(
            Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.Bottom,
            horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            OutlinedTextField(
                value = draft,
                onValueChange = { draft = it },
                modifier = Modifier.weight(1f),
                placeholder = { Text("Message CHERRY AI…") },
                enabled = !busy,
                maxLines = 4,
                shape = RoundedCornerShape(20.dp),
                colors = OutlinedTextFieldDefaults.colors(
                    focusedBorderColor = ChatAccent,
                    unfocusedBorderColor = Color(0xFF303A54),
                    focusedTextColor = Color.White,
                    unfocusedTextColor = Color.White,
                    cursorColor = ChatAccent,
                    focusedPlaceholderColor = ChatMuted,
                    unfocusedPlaceholderColor = ChatMuted
                )
            )
            FilledIconButton(
                onClick = {
                    val message = draft.trim()
                    if (message.isEmpty() || busy) return@FilledIconButton
                    val credential = DeviceCredentialStore.load(context)
                    val accountToken = AccountSessionStore.load()
                    if (credential == null) {
                        status = "Pair this phone with CHERRY AI before sending a message."
                        return@FilledIconButton
                    }
                    if (accountToken.isNullOrBlank()) {
                        status = "Sign in to your CHERRY AI account in Profile before sending a private message."
                        return@FilledIconButton
                    }
                    messages = messages + CompanionChatMessage(message, true)
                    draft = ""
                    busy = true
                    status = "CHERRY AI is thinking…"
                    thread {
                        try {
                            val result = companionChatRequest(
                                credential.getString("backend_url"),
                                "/companion/chat",
                                "POST",
                                credential.getString("device_token"),
                                JSONObject().put("message", message),
                                accountToken
                            )
                            val answer = result.optString("response").trim()
                            if (!result.optBoolean("success") || answer.isEmpty()) {
                                throw IllegalStateException(answer.ifEmpty { "CHERRY AI couldn't prepare a response. Please try again." })
                            }
                            val card = result.optJSONObject("approval_card")
                            val steps = mutableListOf<String>()
                            if (card != null && !card.optBoolean("execution_authorized", true)) {
                                val listed = card.optJSONArray("steps")
                                if (listed != null) {
                                    for (index in 0 until listed.length()) {
                                        val step = listed.optString(index).trim()
                                        if (step.isNotEmpty()) steps.add(step.take(180))
                                    }
                                }
                            }
                            Handler(Looper.getMainLooper()).post {
                                messages = messages + CompanionChatMessage(answer, false, steps)
                                approvalReload += 1
                                status = "Shared chat is ready."
                                busy = false
                            }
                        } catch (error: Exception) {
                            Handler(Looper.getMainLooper()).post {
                                status = error.message ?: "Message failed. Check your connection and try again."
                                busy = false
                            }
                        }
                    }
                },
                enabled = !busy && draft.isNotBlank(),
                modifier = Modifier.size(52.dp),
                colors = IconButtonDefaults.filledIconButtonColors(
                    containerColor = ChatAccent,
                    contentColor = ChatInk
                )
            ) {
                if (busy) {
                    CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                } else {
                    Icon(Icons.Outlined.Send, contentDescription = "Send message")
                }
            }
        }
    }
}

private fun isApprovalId(value: String): Boolean = value.matches(Regex("^[A-Za-z0-9_.:-]{1,100}$"))

private fun parsePendingApprovals(payload: JSONObject): List<PendingApproval> {
    val listed = payload.optJSONArray("approvals") ?: return emptyList()
    val parsed = mutableListOf<PendingApproval>()
    for (index in 0 until listed.length()) {
        val item = listed.optJSONObject(index) ?: continue
        val taskId = item.optString("task_id")
        val stepId = item.optString("step_id")
        val digest = item.optString("confirmation_digest")
        if (!isApprovalId(taskId) || !isApprovalId(stepId) || !digest.matches(Regex("^[a-f0-9]{64}$"))) continue
        val title = item.optString("title").ifBlank { item.optString("capability") }.take(180)
        parsed.add(PendingApproval(taskId, stepId, digest, title, item.optString("goal").take(180)))
        if (parsed.size == 6) break
    }
    return parsed
}

private fun submitPendingApproval(
    context: Context,
    item: PendingApproval,
    approve: Boolean,
    onResult: (String) -> Unit,
) {
    val credential = DeviceCredentialStore.load(context)
    val accountToken = AccountSessionStore.load()
    if (credential == null || accountToken.isNullOrBlank()) {
        onResult("Pair this phone and sign in before approving a step.")
        return
    }
    thread {
        val label = try {
            val path = "/agent/tasks/${item.taskId}/steps/${item.stepId}/" +
                if (approve) "approve-origin" else "reject-origin"
            val body = if (approve) JSONObject().put("confirmation_digest", item.digest) else null
            companionChatRequest(
                credential.getString("backend_url"),
                path,
                "POST",
                credential.getString("device_token"),
                body,
                accountToken
            )
            if (approve) "Approved. The computer can run this step." else "Rejected. This step will not run."
        } catch (error: Exception) {
            error.message ?: "Could not update this step."
        }
        Handler(Looper.getMainLooper()).post { onResult(label) }
    }
}

private fun companionChatRequest(
    baseUrl: String,
    path: String,
    method: String,
    token: String,
    body: JSONObject? = null,
    accountToken: String
): JSONObject {
    require(baseUrl.startsWith("https://") || baseUrl.startsWith("http://")) {
        "Your paired CHERRY AI backend URL is invalid. Re-pair this phone if needed."
    }
    val connection = URL(baseUrl.trimEnd('/') + path).openConnection() as HttpURLConnection
    try {
        connection.requestMethod = method
        connection.connectTimeout = 10000
        connection.readTimeout = 45000
        connection.setRequestProperty("Accept", "application/json")
        connection.setRequestProperty("Authorization", "Bearer $token")
        connection.setRequestProperty("X-VOSI-Account-Token", accountToken)
        if (body != null) {
            connection.doOutput = true
            connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
            connection.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
        }
        val code = connection.responseCode
        val stream = if (code in 200..299) connection.inputStream else connection.errorStream
        val raw = stream?.bufferedReader()?.use { it.readText() } ?: "{}"
        val response = JSONObject(raw)
        if (code !in 200..299) {
            throw IllegalStateException(
                response.optString("detail", "CHERRY AI chat request failed (HTTP $code).")
            )
        }
        return response
    } finally {
        connection.disconnect()
    }
}
