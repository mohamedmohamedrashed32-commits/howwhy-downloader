package com.nazel.downloader;

import android.app.Activity;
import android.content.Intent;
import android.media.MediaPlayer;
import android.net.Uri;
import android.os.Bundle;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.MediaController;
import android.widget.TextView;
import android.widget.VideoView;

/**
 * The platform player: one VideoView with the system's own controls.
 *
 * <p>The page's WebView player exists for a file the platform cannot decode; this
 * activity is what a tap plays. It keeps exactly one MediaPlayer alive (owned by
 * the VideoView), releases it in {@link #onStop()}, and only when the platform
 * reports a decode error does it hand the file to an external player.
 */
public final class PlayerActivity extends Activity {

    public static final String EXTRA_TITLE = "title";

    private VideoView video;
    private FrameLayout root;
    private TextView message;
    private Uri source;
    private String mime = "*/*";

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        requestWindowFeature(Window.FEATURE_NO_TITLE);
        getWindow().setFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN,
                WindowManager.LayoutParams.FLAG_FULLSCREEN);

        root = new FrameLayout(this);
        video = new VideoView(this);
        message = new TextView(this);
        message.setVisibility(View.GONE);
        message.setText("مش قادر أشغل الملف ده بالمشغل الداخلي.");

        root.addView(video, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
        root.addView(message, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT));
        setContentView(root);

        Intent intent = getIntent();
        String value = intent == null ? null : intent.getDataString();
        if (value == null || value.isEmpty()) {
            finish();
            return;
        }
        source = Uri.parse(value);
        String type = intent.getType();
        if (type != null && !type.isEmpty()) {
            mime = type;
        }
        String title = intent.getStringExtra(EXTRA_TITLE);
        if (title != null && !title.isEmpty()) {
            setTitle(title);
        }

        MediaController controls = new MediaController(this);
        controls.setAnchorView(video);
        video.setMediaController(controls);
        video.setOnPreparedListener(new MediaPlayer.OnPreparedListener() {
            public void onPrepared(MediaPlayer player) {
                player.setScreenOnWhilePlaying(true);
            }
        });
        video.setOnErrorListener(new MediaPlayer.OnErrorListener() {
            public boolean onError(MediaPlayer player, int what, int extra) {
                fallBackToAnotherPlayer();
                return true;
            }
        });
        video.setVideoURI(source);
        video.start();
    }

    /** The platform cannot decode this file: let an installed player try. */
    private void fallBackToAnotherPlayer() {
        message.setVisibility(View.VISIBLE);
        try {
            Intent view = new Intent(Intent.ACTION_VIEW);
            view.setDataAndType(source, mime);
            view.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            startActivity(view);
            finish();
        } catch (Exception missing) {
            message.setText("مفيش مشغل على الجهاز يقدر يفتح الملف ده.");
        }
    }

    @Override
    protected void onStop() {
        super.onStop();
        // Pause, do not release: the activity is still alive, and releasing here
        // left a black screen with no player when the user came back to it.
        if (video != null && video.isPlaying()) {
            video.pause();
        }
    }

    @Override
    protected void onStart() {
        super.onStart();
        // Coming back to a player that was paused: the position is kept, so a
        // resume is all it needs.
        if (video != null && source != null && !video.isPlaying()) {
            video.start();
        }
    }

    @Override
    protected void onDestroy() {
        if (video != null) {
            video.stopPlayback();
            video = null;
        }
        super.onDestroy();
    }
}
