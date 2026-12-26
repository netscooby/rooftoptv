import android.os.SystemClock;
import android.view.InputDevice;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;
import android.view.InputEvent;
import java.lang.reflect.Method;

/** Runs in the ADB shell process. Each direction is one held key with genuine repeat counts. */
public final class GuideKeyStress {
    public static void main(String[] args) throws Exception {
        int cadence = Integer.parseInt(args[0]);
        Class<?> managerClass = Class.forName("android.hardware.input.InputManager");
        Object manager = managerClass.getMethod("getInstance").invoke(null);
        Method inject = managerClass.getMethod("injectInputEvent", InputEvent.class, int.class);
        for (int i = 1; i < args.length; i += 2) {
            int key = Integer.parseInt(args[i]);
            int count = Integer.parseInt(args[i + 1]);
            long start = SystemClock.uptimeMillis();
            try {
                for (int repeat = 0; repeat < count; repeat++) {
                    long offset = repeat == 0 ? 0 : 350L + (long) (repeat - 1) * cadence;
                    SystemClock.sleep(Math.max(0, start + offset - SystemClock.uptimeMillis()));
                    send(inject, manager, start, KeyEvent.ACTION_DOWN, key, repeat);
                }
            } finally {
                send(inject, manager, start, KeyEvent.ACTION_UP, key, 0);
            }
        }
    }

    private static void send(Method inject, Object manager, long start, int action, int key, int repeat)
            throws Exception {
        KeyEvent event = new KeyEvent(start, SystemClock.uptimeMillis(), action, key, repeat, 0,
                KeyCharacterMap.VIRTUAL_KEYBOARD, 0, 0, InputDevice.SOURCE_DPAD);
        // Wait for the dispatcher to accept each event so an overloaded emulator
        // cannot silently drop queued input and invalidate the focus assertions.
        if (!Boolean.TRUE.equals(inject.invoke(manager, event, 1))) {
            throw new IllegalStateException("Key injection failed: " + key + ", repeat " + repeat);
        }
    }
}
