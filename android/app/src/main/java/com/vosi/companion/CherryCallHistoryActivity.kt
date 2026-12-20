package com.vosi.companion

import android.app.Activity
import android.app.AlertDialog
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Intent
import android.content.Context
import android.os.Build
import android.os.Bundle
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.core.app.NotificationCompat
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

/** Call-history viewer for the CHERRY AI receptionist backend. */
class CherryCallHistoryActivity : Activity() {
    private lateinit var list: LinearLayout
    private lateinit var status: TextView
    private val prefs by lazy { getSharedPreferences("vosi_companion_settings", Context.MODE_PRIVATE) }
    private val backendBase by lazy { prefs.getString("device_backend_url", "http://127.0.0.1:8001")!!.trimEnd('/') }

    private fun authenticatedConnection(path: String, method: String = "GET"): HttpURLConnection {
        val token = AccountSessionStore.load() ?: throw IllegalStateException("Sign in to your CHERRY AI account to view call history.")
        val conn = URL("$backendBase$path").openConnection() as HttpURLConnection
        conn.connectTimeout = 8000
        conn.readTimeout = 10000
        conn.requestMethod = method
        conn.setRequestProperty("Accept", "application/json")
        conn.setRequestProperty("Authorization", "Bearer $token")
        return conn
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(24,24,24,24) }
        root.addView(TextView(this).apply { text="CHERRY AI Call History"; textSize=24f })
        status = TextView(this).apply { text="Loading calls…"; setPadding(0,12,0,12) }
        root.addView(status)
        root.addView(Button(this).apply { text="Refresh"; setOnClickListener { loadCalls() } })
        val scroll=ScrollView(this)
        list=LinearLayout(this).apply { orientation=LinearLayout.VERTICAL; setPadding(0,12,0,0) }
        scroll.addView(list)
        root.addView(scroll, LinearLayout.LayoutParams(-1,0,1f))
        setContentView(root)
        requestNotificationPermissionIfNeeded()
        loadCalls()
        val requestedCallId=intent.getIntExtra("call_id",-1)
        if(requestedCallId>0) loadDetail(requestedCallId)
    }

    private fun requestNotificationPermissionIfNeeded() {
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(android.Manifest.permission.POST_NOTIFICATIONS), 8802)
        }
    }

    private fun loadCalls() {
        status.text="Connecting to CHERRY AI backend…"
        thread {
            try {
                val conn=authenticatedConnection("/call-receptionist/calls?limit=50")
                val code=conn.responseCode
                val stream=if(code in 200..299) conn.inputStream else conn.errorStream
                val response=stream?.bufferedReader()?.use { it.readText() } ?: "{}"
                conn.disconnect()
                if(code !in 200..299) throw IllegalStateException("Call history request failed (HTTP $code)")
                val calls=JSONObject(response).optJSONArray("calls") ?: JSONArray()
                runOnUiThread {
                    list.removeAllViews()
                    status.text=if(calls.length()==0) "No receptionist calls saved yet." else "Showing ${calls.length()} recent call(s)."
                    for(i in 0 until calls.length()) {
                        val c=calls.getJSONObject(i)
                        addCallCard(c)
                        notifyCallbackOrUrgent(c)
                    }
                }
            } catch(e:Exception) {
                runOnUiThread { status.text="Could not load call history. Check backend URL and connection.\n${e.message ?: "Network error"}" }
            }
        }
    }

    private fun addCallCard(c: JSONObject) {
        val id=c.optInt("id")
        val number=c.optString("caller_number","Unknown number").ifBlank { "Unknown number" }
        val summary=c.optString("summary","").ifBlank { "No summary available" }
        val urgency=c.optString("urgency","unknown")
        val callback=c.optBoolean("callback_requested")
        val card=LinearLayout(this).apply { orientation=LinearLayout.VERTICAL; setPadding(16,16,16,16) }
        card.addView(TextView(this).apply { text="${if(urgency=="urgent") "⚠️ " else ""}$number"; textSize=18f })
        card.addView(TextView(this).apply { text="${c.optString("started_at")}  •  ${c.optInt("duration_seconds")} sec  •  ${c.optString("outcome")}"; textSize=12f })
        card.addView(TextView(this).apply { text=summary; textSize=14f; setPadding(0,8,0,4) })
        if(callback) card.addView(TextView(this).apply {
            text="📞 Callback requested" + c.optString("callback_time").takeIf { it.isNotBlank() }?.let { " • preferred time: $it" }.orEmpty()
            textSize=14f
        })
        card.addView(TextView(this).apply { text="Status: ${c.optString("status","new")}"; textSize=12f })
        card.addView(Button(this).apply { text="Open details"; setOnClickListener { loadDetail(id) } })
        card.addView(Button(this).apply {
            text="Prepare email follow-up"
            setOnClickListener { promptFollowup(id, "google_gmail") }
        })
        card.addView(Button(this).apply {
            text="Prepare calendar event"
            setOnClickListener { promptFollowup(id, "google_calendar") }
        })
        card.addView(Button(this).apply {
            text="Review saved follow-ups"
            setOnClickListener { loadFollowups(id) }
        })
        card.addView(Button(this).apply {
            text="Create CHERRY task"
            setOnClickListener { promptCallTaskHandoff(c) }
        })
        if(c.optString("status")!="callback_done") card.addView(Button(this).apply {
            text="Mark callback complete"
            setOnClickListener { updateStatus(id,"callback_done") }
        })
        if(c.optString("status")=="new") card.addView(Button(this).apply {
            text="Mark reviewed"
            setOnClickListener { updateStatus(id,"reviewed") }
        })
        card.addView(Button(this).apply {
            text="Delete call record"
            setOnClickListener {
                AlertDialog.Builder(this@CherryCallHistoryActivity)
                    .setTitle("Delete call record?")
                    .setMessage("This permanently deletes this call's summary and transcript from CHERRY AI history.")
                    .setNegativeButton("Cancel", null)
                    .setPositiveButton("Delete") { _, _ -> deleteCall(id) }
                    .show()
            }
        })
        list.addView(card)
        list.addView(android.view.View(this).apply { setBackgroundColor(0x22000000) }, LinearLayout.LayoutParams(-1,1))
    }

    private fun loadDetail(id:Int) {
        thread {
            try {
                val conn=authenticatedConnection("/call-receptionist/calls/$id")
                val code=conn.responseCode
                val stream=if(code in 200..299) conn.inputStream else conn.errorStream
                val raw=stream?.bufferedReader()?.use { it.readText() } ?: "{}"
                conn.disconnect()
                if(code !in 200..299) throw IllegalStateException("Call detail request failed (HTTP $code)")
                val data=JSONObject(raw).getJSONObject("call")
                runOnUiThread {
                    val transcript=data.optString("transcript").ifBlank { "No transcript was captured for this call." }
                    AlertDialog.Builder(this)
                        .setTitle("Call details • #$id")
                        .setMessage("Caller: ${data.optString("caller_number")}\nOutcome: ${data.optString("outcome")}\nDuration: ${data.optInt("duration_seconds")} sec\nUrgency: ${data.optString("urgency")}\nCallback requested: ${data.optBoolean("callback_requested")}\n\nSUMMARY\n${data.optString("summary")}\n\nTRANSCRIPT\n$transcript")
                        .setPositiveButton("Close",null).show()
                }
            } catch(e:Exception) { runOnUiThread { Toast.makeText(this,"Could not load call details.",Toast.LENGTH_SHORT).show() } }
        }
    }

    private fun updateStatus(id:Int,value:String) {
        thread {
            try {
                val conn=authenticatedConnection("/call-receptionist/calls/$id/status?status=$value", "PATCH")
                val code=conn.responseCode
                val stream=if(code in 200..299) conn.inputStream else conn.errorStream
                stream?.close()
                conn.disconnect()
                if(code !in 200..299) throw IllegalStateException("Call update failed (HTTP $code)")
                runOnUiThread { Toast.makeText(this,"Call updated",Toast.LENGTH_SHORT).show(); loadCalls() }
            } catch(e:Exception) { runOnUiThread { Toast.makeText(this,"Could not update call status.",Toast.LENGTH_SHORT).show() } }
        }
    }


    private fun deleteCall(id:Int) {
        thread {
            try {
                val conn=authenticatedConnection("/call-receptionist/calls/$id", "DELETE")
                val code=conn.responseCode
                val stream=if(code in 200..299) conn.inputStream else conn.errorStream
                stream?.close()
                conn.disconnect()
                if(code !in 200..299) throw IllegalStateException("Call deletion failed (HTTP $code)")
                runOnUiThread {
                    Toast.makeText(this,"Call record deleted",Toast.LENGTH_SHORT).show()
                    loadCalls()
                }
            } catch(e:Exception) {
                runOnUiThread { Toast.makeText(this,"Could not delete call record.",Toast.LENGTH_SHORT).show() }
            }
        }
    }


    /** Save a provider-free draft; dispatch is available only from the separate approval dialog. */
    private fun promptFollowup(callId:Int, connectorId:String) {
        val email = connectorId == "google_gmail"
        val fields = LinearLayout(this).apply { orientation=LinearLayout.VERTICAL; setPadding(32,12,32,4) }
        fun addField(hint:String, multiline:Boolean=false): android.widget.EditText {
            return android.widget.EditText(this).apply {
                this.hint=hint
                if(multiline) { minLines=3; inputType=android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_MULTI_LINE }
                fields.addView(this)
            }
        }
        val recipient=if(email) addField("Recipient email address") else null
        val subject=if(email) addField("Email subject") else null
        val body=if(email) addField("Email body",true) else null
        val summary=if(!email) addField("Event title") else null
        val description=if(!email) addField("Event description",true) else null
        val start=if(!email) addField("Start (ISO 8601 with offset)") else null
        val end=if(!email) addField("End (ISO 8601 with offset)") else null
        val timezone=if(!email) addField("Timezone (e.g. Asia/Kolkata)") else null
        AlertDialog.Builder(this)
            .setTitle(if(email) "Prepare email draft" else "Prepare calendar draft")
            .setMessage("Saving a draft does not send an email or create an event.")
            .setView(fields).setNegativeButton("Cancel",null)
            .setPositiveButton("Save draft") { _, _ ->
                val payload=JSONObject()
                if(email) {
                    payload.put("recipient",recipient?.text?.toString()?.trim().orEmpty())
                    payload.put("subject",subject?.text?.toString()?.trim().orEmpty())
                    payload.put("body",body?.text?.toString()?.trim().orEmpty())
                } else {
                    payload.put("summary",summary?.text?.toString()?.trim().orEmpty())
                    payload.put("description",description?.text?.toString()?.trim().orEmpty())
                    payload.put("start",start?.text?.toString()?.trim().orEmpty())
                    payload.put("end",end?.text?.toString()?.trim().orEmpty())
                    payload.put("timezone",timezone?.text?.toString()?.trim().orEmpty())
                }
                createFollowupDraft(callId,connectorId,if(email) "send" else "create_event",payload)
            }.show()
    }

    private fun createFollowupDraft(callId:Int, connectorId:String, operation:String, payload:JSONObject) {
        thread {
            try {
                val conn=authenticatedConnection("/call-receptionist/calls/$callId/followups","POST")
                conn.doOutput=true
                conn.setRequestProperty("Content-Type","application/json")
                val request=JSONObject().put("connector_id",connectorId).put("operation",operation).put("payload",payload)
                conn.outputStream.use { it.write(request.toString().toByteArray(Charsets.UTF_8)) }
                val code=conn.responseCode
                val stream=if(code in 200..299) conn.inputStream else conn.errorStream
                val raw=stream?.bufferedReader()?.use { it.readText() } ?: "{}"
                conn.disconnect()
                if(code !in 200..299) throw IllegalStateException("Draft validation failed (HTTP $code)")
                val item=JSONObject(raw).getJSONObject("followup")
                val id=item.getString("followup_id")
                val digest=item.getString("confirmation_digest")
                runOnUiThread {
                    val isEmail=connectorId=="google_gmail"
                    val review=if(isEmail)
                        "To: ${payload.optString("recipient")}\nSubject: ${payload.optString("subject")}\n\n${payload.optString("body")}\n\nNothing has been sent yet."
                    else
                        "Event: ${payload.optString("summary")}\nStart: ${payload.optString("start")}\nEnd: ${payload.optString("end")}\nTimezone: ${payload.optString("timezone")}\n\nNothing has been created yet."
                    AlertDialog.Builder(this).setTitle(if(isEmail) "Review email before sending" else "Review event before creating")
                        .setMessage(review + "\n\nApprove only if every detail is correct.")
                        .setNegativeButton("Keep as draft",null)
                        .setPositiveButton(if(isEmail) "Approve & send" else "Approve & create") { _, _ -> approveFollowup(id,digest) }
                        .show()
                }
            } catch(e:Exception) {
                runOnUiThread { Toast.makeText(this,"Could not save follow-up draft. Check the details and connection.",Toast.LENGTH_LONG).show() }
            }
        }
    }

    private fun approveFollowup(followupId:String, digest:String) {
        thread {
            try {
                val conn=authenticatedConnection("/call-receptionist/followups/$followupId/approve","POST")
                conn.doOutput=true
                conn.setRequestProperty("Content-Type","application/json")
                val request=JSONObject().put("confirmation_digest",digest)
                conn.outputStream.use { it.write(request.toString().toByteArray(Charsets.UTF_8)) }
                val code=conn.responseCode
                val stream=if(code in 200..299) conn.inputStream else conn.errorStream
                val raw=stream?.bufferedReader()?.use { it.readText() } ?: "{}"
                conn.disconnect()
                val response=JSONObject(raw)
                if(code !in 200..299) throw IllegalStateException("Approval failed (HTTP $code)")
                val completed=response.optString("status")=="completed"
                runOnUiThread {
                    Toast.makeText(this,if(completed) "Approved action completed." else "Action needs manual review. Do not retry automatically.",Toast.LENGTH_LONG).show()
                }
            } catch(e:Exception) {
                runOnUiThread { Toast.makeText(this,"Approval outcome could not be confirmed. Check follow-up status and connector receipts before retrying.",Toast.LENGTH_LONG).show() }
            }
        }
    }


    private fun loadFollowups(callId:Int) {
        thread {
            try {
                val conn=authenticatedConnection("/call-receptionist/followups?limit=100")
                val code=conn.responseCode
                val stream=if(code in 200..299) conn.inputStream else conn.errorStream
                val raw=stream?.bufferedReader()?.use { it.readText() } ?: "{}"
                conn.disconnect()
                if(code !in 200..299) throw IllegalStateException("Follow-up list failed (HTTP $code)")
                val all=JSONObject(raw).optJSONArray("followups") ?: JSONArray()
                val pending=ArrayList<JSONObject>()
                for(i in 0 until all.length()) {
                    val item=all.getJSONObject(i)
                    if(item.optInt("call_id")==callId && item.optString("status")=="pending") pending.add(item)
                }
                runOnUiThread {
                    if(pending.isEmpty()) {
                        Toast.makeText(this,"No pending saved follow-ups for this call.",Toast.LENGTH_SHORT).show()
                    } else {
                        val labels=pending.map { item ->
                            val provider=if(item.optString("connector_id")=="google_gmail") "Email" else "Calendar"
                            "$provider • ${item.optString("operation")} • Pending"
                        }.toTypedArray()
                        AlertDialog.Builder(this).setTitle("Saved follow-ups")
                            .setItems(labels) { _, which -> showSavedFollowupReview(pending[which]) }
                            .setNegativeButton("Close",null).show()
                    }
                }
            } catch(e:Exception) {
                runOnUiThread { Toast.makeText(this,"Could not load saved follow-ups.",Toast.LENGTH_LONG).show() }
            }
        }
    }

    private fun showSavedFollowupReview(item:JSONObject) {
        val payload=item.optJSONObject("payload") ?: JSONObject()
        val email=item.optString("connector_id")=="google_gmail"
        val details=if(email)
            "To: ${payload.optString("recipient")}\nSubject: ${payload.optString("subject")}\n\n${payload.optString("body")}"
        else
            "Event: ${payload.optString("summary")}\nStart: ${payload.optString("start")}\nEnd: ${payload.optString("end")}\nTimezone: ${payload.optString("timezone")}"
        AlertDialog.Builder(this)
            .setTitle(if(email) "Review saved email" else "Review saved calendar event")
            .setMessage(details + "\n\nApprove only if the exact details are correct.")
            .setNegativeButton("Close",null)
            .setNeutralButton("Reject") { _, _ -> rejectFollowup(item.optString("followup_id")) }
            .setPositiveButton(if(email) "Approve & send" else "Approve & create") { _, _ ->
                approveFollowup(item.optString("followup_id"),item.optString("confirmation_digest"))
            }.show()
    }

    private fun rejectFollowup(followupId:String) {
        thread {
            try {
                val conn=authenticatedConnection("/call-receptionist/followups/$followupId/reject","POST")
                val code=conn.responseCode
                val stream=if(code in 200..299) conn.inputStream else conn.errorStream
                stream?.close()
                conn.disconnect()
                if(code !in 200..299) throw IllegalStateException("Reject failed (HTTP $code)")
                runOnUiThread { Toast.makeText(this,"Follow-up rejected.",Toast.LENGTH_SHORT).show() }
            } catch(e:Exception) {
                runOnUiThread { Toast.makeText(this,"Could not reject follow-up.",Toast.LENGTH_LONG).show() }
            }
        }
    }


    private fun promptCallTaskHandoff(call:JSONObject) {
        val callId=call.optInt("id")
        val titleInput=android.widget.EditText(this).apply {
            hint="Task title"
            setText(if(call.optBoolean("callback_requested")) "Return caller's call" else "Review caller request")
        }
        val detailsInput=android.widget.EditText(this).apply {
            hint="Task details"; minLines=3
            inputType=android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_MULTI_LINE
            setText(call.optString("summary"))
        }
        val fields=LinearLayout(this).apply { orientation=LinearLayout.VERTICAL; setPadding(32,8,32,4); addView(titleInput); addView(detailsInput) }
        val suggested=if(call.optBoolean("callback_requested")) "callback" else "review"
        AlertDialog.Builder(this).setTitle("Create CHERRY AI task")
            .setMessage("This creates a reviewable task handoff. It will not place a call or execute a device action.")
            .setView(fields).setNegativeButton("Cancel",null)
            .setPositiveButton("Save task") { _, _ ->
                val title=titleInput.text.toString().trim()
                if(title.isBlank()) Toast.makeText(this,"Enter a task title.",Toast.LENGTH_SHORT).show()
                else saveCallTaskHandoff(callId,title,detailsInput.text.toString().trim(),suggested)
            }.show()
    }

    private fun saveCallTaskHandoff(callId:Int,title:String,details:String,suggested:String) {
        thread {
            try {
                val payload=JSONObject().put("title",title).put("details",details).put("suggested_action",suggested)
                val conn=authenticatedConnection("/call-receptionist/calls/$callId/tasks","POST")
                conn.doOutput=true; conn.setRequestProperty("Content-Type","application/json")
                conn.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }
                val code=conn.responseCode
                val stream=if(code in 200..299) conn.inputStream else conn.errorStream
                val raw=stream?.bufferedReader()?.use { it.readText() } ?: "{}"; conn.disconnect()
                if(code !in 200..299) throw IllegalStateException("Task handoff failed (HTTP $code)")
                val handoff=JSONObject(raw).getJSONObject("handoff")
                runOnUiThread {
                    AlertDialog.Builder(this).setTitle("Task saved for review")
                        .setMessage("${handoff.optString("title")}\n\nNo device action has been executed.")
                        .setPositiveButton("View task inbox") { _, _ -> loadCallTaskHandoffs() }
                        .setNegativeButton("Close",null).show()
                }
            } catch(e:Exception) { runOnUiThread { Toast.makeText(this,"Could not save task handoff.",Toast.LENGTH_LONG).show() } }
        }
    }

    private fun loadCallTaskHandoffs() {
        thread {
            try {
                val conn=authenticatedConnection("/call-receptionist/tasks?limit=50")
                val code=conn.responseCode
                val stream=if(code in 200..299) conn.inputStream else conn.errorStream
                val raw=stream?.bufferedReader()?.use { it.readText() } ?: "{}"; conn.disconnect()
                if(code !in 200..299) throw IllegalStateException("Task inbox failed")
                val tasks=JSONObject(raw).optJSONArray("tasks") ?: JSONArray()
                val pending=ArrayList<JSONObject>()
                for(i in 0 until tasks.length()) { val item=tasks.getJSONObject(i); if(item.optString("status")=="pending") pending.add(item) }
                runOnUiThread {
                    if(pending.isEmpty()) Toast.makeText(this,"No pending call tasks.",Toast.LENGTH_SHORT).show()
                    else AlertDialog.Builder(this).setTitle("Call task inbox")
                        .setItems(pending.map { "${it.optString("title")} • Call #${it.optInt("call_id")}" }.toTypedArray()) { _,which -> reviewCallTaskHandoff(pending[which]) }
                        .setNegativeButton("Close",null).show()
                }
            } catch(e:Exception) { runOnUiThread { Toast.makeText(this,"Could not load call task inbox.",Toast.LENGTH_LONG).show() } }
        }
    }

    private fun reviewCallTaskHandoff(item:JSONObject) {
        AlertDialog.Builder(this).setTitle(item.optString("title"))
            .setMessage(item.optString("details") + "\n\nSuggested action: " + item.optString("suggested_action") + "\n\nReview handoff only; no device command will run.")
            .setNegativeButton("Dismiss") { _, _ -> updateCallTaskHandoff(item.optString("handoff_id"),"dismissed") }
            .setPositiveButton("Mark reviewed") { _, _ -> updateCallTaskHandoff(item.optString("handoff_id"),"reviewed") }.show()
    }

    private fun updateCallTaskHandoff(id:String,state:String) {
        thread {
            try {
                val payload=JSONObject().put("status",state)
                val conn=authenticatedConnection("/call-receptionist/tasks/$id","PATCH")
                conn.doOutput=true; conn.setRequestProperty("Content-Type","application/json")
                conn.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }
                val code=conn.responseCode
                val stream=if(code in 200..299) conn.inputStream else conn.errorStream
                stream?.close(); conn.disconnect()
                if(code !in 200..299) throw IllegalStateException("Task update failed")
                runOnUiThread { Toast.makeText(this,"Task handoff updated.",Toast.LENGTH_SHORT).show() }
            } catch(e:Exception) { runOnUiThread { Toast.makeText(this,"Could not update task handoff.",Toast.LENGTH_LONG).show() } }
        }
    }

    private fun notifyCallbackOrUrgent(c:JSONObject) {
        val id=c.optInt("id")
        val urgent=c.optString("urgency")=="urgent"
        val callback=c.optBoolean("callback_requested")
        if(!urgent && !callback) return
        val key="call_notice_$id"
        if(prefs.getBoolean(key,false)) return
        if(Build.VERSION.SDK_INT>=33 && checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)!=android.content.pm.PackageManager.PERMISSION_GRANTED) return
        val manager=getSystemService(NotificationManager::class.java)
        val channel="cherry_call_summary"
        if(Build.VERSION.SDK_INT>=26) manager.createNotificationChannel(NotificationChannel(channel,"Call summaries and callbacks",NotificationManager.IMPORTANCE_HIGH))
        val title=if(urgent) "Urgent call needs attention" else "Callback requested"
        val text="${c.optString("caller_number","Unknown caller")}: ${c.optString("summary","").take(120)}"
        val openIntent=Intent(this,CherryCallHistoryActivity::class.java).apply {
            putExtra("call_id",id)
            flags=Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val pending=PendingIntent.getActivity(this,20000+id,openIntent,PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val notification=NotificationCompat.Builder(this,channel)
            .setContentIntent(pending)
            .setSmallIcon(android.R.drawable.sym_action_call)
            .setContentTitle(title).setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setAutoCancel(true).build()
        manager.notify(20000+id,notification)
        prefs.edit().putBoolean(key,true).apply()
    }
}
