package local.dotbridge.ime;
import android.content.*;
import android.inputmethodservice.InputMethodService;
import android.view.inputmethod.InputConnection;
import android.util.Base64;
import java.nio.charset.StandardCharsets;

public final class DotIME extends InputMethodService {
    private final BroadcastReceiver input = new Receiver(this);
    static final class Receiver extends BroadcastReceiver {
        final DotIME service;
        Receiver(DotIME s) { service = s; }
        public void onReceive(Context ctx, Intent intent) {
            InputConnection target = service.getCurrentInputConnection();
            String encoded = intent.getStringExtra("payload");
            if (target == null || encoded == null || encoded.length()>4096) return;
            try {
                String text = new String(Base64.decode(encoded, Base64.DEFAULT), StandardCharsets.UTF_8);
                if (target.commitText(text,1)) setResultCode(71);
            } catch (IllegalArgumentException ignored) {}
        }
    };
    public void onCreate() {
        super.onCreate();
        registerReceiver(input,new IntentFilter("local.dotbridge.INPUT"),"android.permission.DUMP",null);
    }
    public void onDestroy() { unregisterReceiver(input); super.onDestroy(); }
    public boolean onEvaluateInputViewShown() { return false; }
}

