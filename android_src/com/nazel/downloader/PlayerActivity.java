package com.nazel.downloader;

import android.app.Activity;
import android.content.Intent;
import android.media.MediaPlayer;
import android.net.Uri;
import android.os.Bundle;
import android.view.Gravity;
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
 * the VideoView), releases it in {@link #onDestroy()}, and only when the platform
 * reports a decode error does it hand the file to an external player.
 *
 * <p>Leaving the player and coming back keeps the position, and it resumes only
 * if it was playing: a video the user paused stays paused.
 */
public final class PlayerActivity extends Activity {

    public static final String EXTRA_TITLE = "title";

    private static final String STATE_POSITION = "position";
    private static final String STATE_PLAYING = "wasPlaying";

    private VideoView video;
    private FrameLayout root;
    private TextView message;
    private Uri source;
    private String mime = "*/*";
    private int position;
    // A tap on a download starts playing; after that the user's own choice rules.
    private boolean wasPlaying = true;
    private boolean prepared;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        requestWindowFeature(Window.FEATURE_NO_TITLE);
        getWindow().setFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN,
                WindowManager.LayoutParams.FLAG_FULLSCREEN);

        root = new FrameLayout(this);
        root.setBackgroundColor(android.graphics.Color.BLACK);
        video = new VideoView(this);
        message = new TextView(this);
        message.setVisibility(View.GONE);
        message.setText("مش قادر أشغل الملف ده بالمشغل الداخلي.");

        FrameLayout.LayoutParams fill = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT);
        fill.gravity = Gravity.CENTER;
        root.addView(video, fill);
        FrameLayout.LayoutParams notice = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT);
        notice.gravity = Gravity.CENTER;
        root.addView(message, notice);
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

        if (state != null) {
            position = state.getInt(STATE_POSITION, 0);
            wasPlaying = state.getBoolean(STATE_PLAYING, false);
        }

        MediaController controls = new MediaController(this);
        controls.setAnchorView(video);
        video.setMediaController(controls);
        video.setOnPreparedListener(new MediaPlayer.OnPreparedListener() {
            public void onPrepared(MediaPlayer player) {
                player.setScreenOnWhilePlaying(true);
                prepared = true;
                if (position > 0) {
                    video.seekTo(position);
                }
                if (wasPlaying) {
                    video.start();
                }
            }
        });
        video.setOnErrorListener(new MediaPlayer.OnErrorListener() {
            public boolean onError(MediaPlayer player, int what, int extra) {
                if (!isFinishing()) {
                    fallBackToAnotherPlayer();
                }
                return true;
            }
        });
        video.setVideoURI(source);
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
    protected void onPause() {
        super.onPause();
        // Pause, do not release: releasing here left a black screen with no
        // player when the user came back to it. The position and the user's own
        // play/pause state are what the return trip needs.
        // Only a prepared player knows where it is: reading it before that would
        // record a zero the user never chose, and the return trip would restart
        // the video from the beginning.
        if (video != null && prepared) {
            rememberPosition(true);
            wasPlaying = video.isPlaying();
            if (wasPlaying) {
                video.pause();
            }
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (video != null && prepared) {
            if (position > 0) {
                video.seekTo(position);
            }
            if (wasPlaying) {
                video.start();
            }
        }
    }

    @Override
    protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        rememberPosition();
        state.putInt(STATE_POSITION, position);
        state.putBoolean(STATE_PLAYING, wasPlaying);
    }

    private void rememberPosition() {
        rememberPosition(false);
    }

    /**
     * Take the player's position, optionally including zero.
     *
     * <p>Zero is usually a player that has not started, and then the position
     * already held is the better one - but it is also where a user who went back
     * to the beginning left the video, and that has to be remembered too.
     */
    private void rememberPosition(boolean includeZero) {
        try {
            int current = video.getCurrentPosition();
            if (current > 0 || (includeZero && current == 0)) {
                position = current;
            }
        } catch (RuntimeException ignored) {
            // Not prepared yet: the position we already hold is the better one.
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
