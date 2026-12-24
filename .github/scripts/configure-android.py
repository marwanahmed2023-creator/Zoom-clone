from pathlib import Path
import re

root = Path("android/app/src/main")
java = root / "java/com/marwanahmed/convo"
java.mkdir(parents=True, exist_ok=True)

(java / "MainActivity.java").write_text(r'''package com.marwanahmed.convo;

import android.Manifest;
import android.app.AlarmManager;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.webkit.WebView;
import com.getcapacitor.BridgeActivity;
import androidx.core.app.ActivityCompat;

public class MainActivity extends BridgeActivity {
    @Override
    public void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        WebView webView = getBridge().getWebView();
        webView.addJavascriptInterface(new ConvoNativeBridge(this), "ConvoNative");
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            ActivityCompat.requestPermissions(this,
                new String[]{Manifest.permission.POST_NOTIFICATIONS}, 7301);
        }
    }

    void requestExactAlarmAccess() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            AlarmManager alarms = (AlarmManager) getSystemService(ALARM_SERVICE);
            if (alarms != null && !alarms.canScheduleExactAlarms()) {
                try {
                    Intent intent = new Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM,
                        Uri.parse("package:" + getPackageName()));
                    startActivity(intent);
                } catch (Exception ignored) {}
            }
        }
    }
}
''')

(java / "ConvoNativeBridge.java").write_text(r'''package com.marwanahmed.convo;

import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.webkit.JavascriptInterface;

public class ConvoNativeBridge {
    private final MainActivity activity;
    ConvoNativeBridge(MainActivity activity) { this.activity = activity; }

    @JavascriptInterface
    public void startMonitoring(String identity) {
        if (identity == null || identity.trim().isEmpty()) return;
        String clean = identity.trim();
        try {
            Intent intent = new Intent(activity, IncomingCallMonitorService.class);
            intent.putExtra("identity", clean);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                activity.startForegroundService(intent);
            } else {
                activity.startService(intent);
            }
            activity.runOnUiThread(() -> {
                try { activity.requestExactAlarmAccess(); }
                catch (RuntimeException error) {
                    android.util.Log.e("ConvoNative", "Exact alarm permission screen could not open", error);
                }
            });
        } catch (RuntimeException error) {
            // A native service-start restriction must not crash the WebView/app.
            android.util.Log.e("ConvoNative", "Could not start incoming-call monitor", error);
        }
    }

    @JavascriptInterface
    public void stopRingtone(String room) {
        activity.stopService(new Intent(activity, CallRingtoneService.class));
        CallAlarmReceiver.cancel(activity, room);
    }
}
''')

(java / "IncomingCallMonitorService.java").write_text(r'''package com.marwanahmed.convo;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import androidx.core.app.NotificationCompat;
import org.json.JSONArray;
import org.json.JSONObject;
import java.net.HttpURLConnection;
import java.net.URLEncoder;
import java.net.URL;
import java.nio.charset.StandardCharsets;

public class IncomingCallMonitorService extends Service {
    private static final String CHANNEL = "convo_call_monitor";
    private static final int NOTIFICATION_ID = 7302;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private String identity = "";
    private String activeRoom = "";
    private String activeCaller = "";
    private boolean checking = false;

    private final Runnable poll = new Runnable() {
        @Override public void run() {
            if (!checking) {
                checking = true;
                new Thread(() -> checkCalls()).start();
            }
            handler.postDelayed(this, 3000);
        }
    };

    @Override public void onCreate() {
        super.onCreate();
        createChannel();
        startForeground(NOTIFICATION_ID, buildNotification("Waiting for incoming calls"));
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && intent.hasExtra("identity")) {
            identity = intent.getStringExtra("identity").trim();
        }
        handler.removeCallbacks(poll);
        handler.post(poll);
        return START_STICKY;
    }

    private void checkCalls() {
        String foundRoom = "";
        String foundCaller = "";
        HttpURLConnection connection = null;
        try {
            String encoded = URLEncoder.encode(identity, "UTF-8");
            URL url = new URL("https://zoom-clone.pages.dev/api/call?type=incoming&identity=" + encoded);
            connection = (HttpURLConnection) url.openConnection();
            connection.setConnectTimeout(3500);
            connection.setReadTimeout(3500);
            connection.setRequestMethod("GET");
            if (connection.getResponseCode() == 200) {
                byte[] bytes = connection.getInputStream().readAllBytes();
                JSONObject result = new JSONObject(new String(bytes, StandardCharsets.UTF_8));
                JSONArray calls = result.optJSONArray("calls");
                if (calls != null && calls.length() > 0) {
                    JSONObject call = calls.getJSONObject(0);
                    foundRoom = call.optString("room", "");
                    foundCaller = call.optString("caller", "Incoming call");
                }
            }
        } catch (Exception ignored) {
        } finally {
            if (connection != null) connection.disconnect();
        }

        final String room = foundRoom;
        final String caller = foundCaller;
        handler.post(() -> {
            checking = false;
            if (!room.isEmpty()) {
                if (!room.equals(activeRoom)) {
                    if (!activeRoom.isEmpty()) CallAlarmReceiver.cancel(this, activeRoom);
                    activeRoom = room;
                    activeCaller = caller;
                    CallAlarmReceiver.schedule(this, room, caller);
                    updateNotification("Incoming call from " + caller);
                }
            } else if (!activeRoom.isEmpty()) {
                CallAlarmReceiver.cancel(this, activeRoom);
                CallRingtoneService.stopNow(this);
                activeRoom = "";
                activeCaller = "";
                updateNotification("Waiting for incoming calls");
            }
        });
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationChannel channel = new NotificationChannel(
                CHANNEL, "Convo call monitoring", NotificationManager.IMPORTANCE_LOW);
            channel.setDescription("Keeps incoming-call detection active while Convo is in the background.");
            getSystemService(NotificationManager.class).createNotificationChannel(channel);
        }
    }

    private Notification buildNotification(String text) {
        return new NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.sym_action_call)
            .setContentTitle("Convo is monitoring calls")
            .setContentText(text)
            .setOngoing(true)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .build();
    }

    private void updateNotification(String text) {
        NotificationManager manager = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        manager.notify(NOTIFICATION_ID, buildNotification(text));
    }

    @Override public void onDestroy() {
        handler.removeCallbacksAndMessages(null);
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) { return null; }
}
''')

(java / "CallAlarmReceiver.java").write_text(r'''package com.marwanahmed.convo;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Build;

public class CallAlarmReceiver extends BroadcastReceiver {
    static PendingIntent pendingIntent(Context context, String room) {
        if (room == null || room.isEmpty()) return null;
        Intent intent = new Intent(context, CallAlarmReceiver.class);
        intent.setAction("com.marwanahmed.convo.CALL_ALARM." + room);
        intent.putExtra("room", room);
        return PendingIntent.getBroadcast(context, room.hashCode(), intent,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    static void schedule(Context context, String room, String caller) {
        try {
            AlarmManager manager = (AlarmManager) context.getSystemService(Context.ALARM_SERVICE);
            PendingIntent pending = pendingIntent(context, room);
            if (manager == null || pending == null) return;
            Intent alarmIntent = new Intent(context, CallAlarmReceiver.class);
            alarmIntent.setAction("com.marwanahmed.convo.CALL_ALARM." + room);
            alarmIntent.putExtra("room", room);
            alarmIntent.putExtra("caller", caller);
            PendingIntent alarm = PendingIntent.getBroadcast(context, room.hashCode(), alarmIntent,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            long trigger = System.currentTimeMillis() + 1000L;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && !manager.canScheduleExactAlarms()) {
                    manager.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, trigger, alarm);
                } else {
                    manager.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, trigger, alarm);
                }
            } else {
                manager.setExact(AlarmManager.RTC_WAKEUP, trigger, alarm);
            }
        } catch (Exception ignored) {}
    }

    static void cancel(Context context, String room) {
        try {
            AlarmManager manager = (AlarmManager) context.getSystemService(Context.ALARM_SERVICE);
            Intent intent = new Intent(context, CallAlarmReceiver.class);
            intent.setAction("com.marwanahmed.convo.CALL_ALARM." + room);
            PendingIntent pending = PendingIntent.getBroadcast(context, room.hashCode(), intent,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            if (manager != null) manager.cancel(pending);
            pending.cancel();
        } catch (Exception ignored) {}
    }

    @Override public void onReceive(Context context, Intent intent) {
        Intent service = new Intent(context, CallRingtoneService.class);
        service.setAction(CallRingtoneService.ACTION_START);
        service.putExtra("room", intent.getStringExtra("room"));
        service.putExtra("caller", intent.getStringExtra("caller"));
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) context.startForegroundService(service);
        else context.startService(service);
    }
}
''')

(java / "CallRingtoneService.java").write_text(r'''package com.marwanahmed.convo;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Intent;
import android.media.AudioAttributes;
import android.media.Ringtone;
import android.media.RingtoneManager;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import androidx.core.app.NotificationCompat;

public class CallRingtoneService extends Service {
    static final String ACTION_START = "com.marwanahmed.convo.START_RINGTONE";
    static final String ACTION_STOP = "com.marwanahmed.convo.STOP_RINGTONE";
    private static final String CHANNEL = "convo_incoming_call";
    private static final int NOTIFICATION_ID = 7303;
    private static CallRingtoneService instance;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private Ringtone ringtone;
    private String currentRoom = "";

    private final Runnable timeout = () -> stopSelf();

    static void stopNow(android.content.Context context) {
        context.stopService(new Intent(context, CallRingtoneService.class));
    }

    @Override public void onCreate() {
        super.onCreate();
        instance = this;
        createChannel();
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null ? ACTION_STOP : intent.getAction();
        if (ACTION_STOP.equals(action)) {
            stopSound();
            stopForeground(true);
            stopSelf();
            return START_NOT_STICKY;
        }
        currentRoom = intent == null ? "" : intent.getStringExtra("room");
        String caller = intent == null ? "Someone" : intent.getStringExtra("caller");
        startForeground(NOTIFICATION_ID, buildNotification(caller == null ? "Incoming call" : caller + " is calling"));
        stopSound();
        try {
            Uri uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE);
            if (uri == null) uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM);
            ringtone = RingtoneManager.getRingtone(this, uri);
            if (ringtone != null) {
                if (Build.VERSION.SDK_INT >= 28) {
                    ringtone.setLooping(true);
                    ringtone.setAudioAttributes(new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_ALARM)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build());
                }
                ringtone.play();
            }
        } catch (Exception ignored) {}
        handler.removeCallbacks(timeout);
        handler.postDelayed(timeout, 120000L);
        return START_NOT_STICKY;
    }

    private void stopSound() {
        handler.removeCallbacks(timeout);
        try { if (ringtone != null && ringtone.isPlaying()) ringtone.stop(); } catch (Exception ignored) {}
        ringtone = null;
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationChannel channel = new NotificationChannel(
                CHANNEL, "Incoming Convo calls", NotificationManager.IMPORTANCE_HIGH);
            channel.setDescription("Ringtone for incoming Convo calls.");
            channel.setSound(null, null);
            getSystemService(NotificationManager.class).createNotificationChannel(channel);
        }
    }

    private Notification buildNotification(String text) {
        return new NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.sym_call_incoming)
            .setContentTitle("Incoming Convo call")
            .setContentText(text)
            .setCategory(NotificationCompat.CATEGORY_CALL)
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setOngoing(true)
            .build();
    }

    @Override public void onDestroy() {
        stopSound();
        if (instance == this) instance = null;
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) { return null; }
}
''')

manifest = root / "AndroidManifest.xml"
s = manifest.read_text()
perms = [
    '    <uses-permission android:name="android.permission.INTERNET" />',
    '    <uses-permission android:name="android.permission.CAMERA" />',
    '    <uses-permission android:name="android.permission.RECORD_AUDIO" />',
    '    <uses-permission android:name="android.permission.MODIFY_AUDIO_SETTINGS" />',
    '    <uses-permission android:name="android.permission.FOREGROUND_SERVICE" />',
    '    <uses-permission android:name="android.permission.FOREGROUND_SERVICE_DATA_SYNC" />',
    '    <uses-permission android:name="android.permission.FOREGROUND_SERVICE_MEDIA_PLAYBACK" />',
    '    <uses-permission android:name="android.permission.POST_NOTIFICATIONS" />',
    '    <uses-permission android:name="android.permission.SCHEDULE_EXACT_ALARM" />',
    '    <uses-permission android:name="android.permission.WAKE_LOCK" />',
]
app_marker = '    <application'
if app_marker not in s:
    raise SystemExit("Android manifest application tag not found")
for permission in perms:
    if permission not in s:
        s = s.replace(app_marker, permission + "\n" + app_marker, 1)

service_declarations = '''
        <service
            android:name=".IncomingCallMonitorService"
            android:enabled="true"
            android:exported="false"
            android:foregroundServiceType="dataSync" />
        <service
            android:name=".CallRingtoneService"
            android:enabled="true"
            android:exported="false"
            android:foregroundServiceType="mediaPlayback" />
        <receiver
            android:name=".CallAlarmReceiver"
            android:enabled="true"
            android:exported="false" />
'''
if ".IncomingCallMonitorService" not in s:
    s = s.replace("    </application>", service_declarations + "    </application>")
manifest.write_text(s)
print("Native call alarm and ringtone services configured.")
