package com.nazel.downloader;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.TextView;

import androidx.media3.common.MediaItem;
import androidx.media3.common.PlaybackException;
import androidx.media3.common.Player;
import androidx.media3.exoplayer.ExoPlayer;
import androidx.media3.ui.PlayerView;

/**
 * Media3 / ExoPlayer video player with persistent breakpoint resume and clean
 * fallback to an external player when a codec cannot be decoded locally.
 */
public final class PlayerActivity extends Activity {

    public static final String EXTRA_TITLE = "title";

    private static final String PREFS_NAME = "nazel_player_prefs";
    private static final String STATE_POSITION = "position";
    private static final String STATE_PLAYING = "wasPlaying";

    private ExoPlayer player;
    private PlayerView playerView;
    private TextView message;
    private Uri source;
    private String sourceKey;
    private String mime = "*/*";
    private long position;
    private boolean wasPlaying = true;
    private SharedPreferences prefs;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        requestWindowFeature(Window.FEATURE_NO_TITLE);
        getWindow().setFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN,
                WindowManager.LayoutParams.FLAG_FULLSCREEN);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(android.graphics.Color.BLACK);

        playerView = new PlayerView(this);
        playerView.setUseController(true);
        playerView.setKeepScreenOn(true);

        message = new TextView(this);
        message.setVisibility(View.GONE);
        message.setTextColor(android.graphics.Color.WHITE);
        message.setText("مش قادر أشغل الملف ده بالمشغل الداخلي.");

        FrameLayout.LayoutParams fill = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT);
        fill.gravity = Gravity.CENTER;
        root.addView(playerView, fill);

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
        sourceKey = "pos:" + value;
        String type = intent.getType();
        if (type != null && !type.isEmpty()) {
            mime = type;
        }
        String title = intent.getStringExtra(EXTRA_TITLE);
        if (title != null && !title.isEmpty()) {
            setTitle(title);
        }

        prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE);
        if (state != null) {
            position = state.getLong(STATE_POSITION, 0L);
            wasPlaying = state.getBoolean(STATE_PLAYING, false);
        } else {
            position = Math.max(0L, prefs.getLong(sourceKey, 0L));
            wasPlaying = true;
        }

        player = new ExoPlayer.Builder(this).build();
        playerView.setPlayer(player);
        player.addListener(new Player.Listener() {
            @Override
            public void onPlaybackStateChanged(int playbackState) {
                if (playbackState == Player.STATE_ENDED && prefs != null && sourceKey != null) {
                    position = 0L;
                    prefs.edit().remove(sourceKey).apply();
                }
            }

            @Override
            public void onPlayerError(PlaybackException error) {
                if (!isFinishing()) {
                    fallBackToAnotherPlayer();
                }
            }
        });

        MediaItem.Builder itemBuilder = new MediaItem.Builder().setUri(source);
        if (!"*/*".equals(mime)) {
            itemBuilder.setMimeType(mime);
        }
        player.setMediaItem(itemBuilder.build());
        if (position > 0L) {
            player.seekTo(position);
        }
        player.setPlayWhenReady(wasPlaying);
        player.prepare();
    }

    /** If Media3 cannot decode this file, hand it to an installed player. */
    private void fallBackToAnotherPlayer() {
        message.setVisibility(View.VISIBLE);
        try {
            Intent view = new Intent(Intent.ACTION_VIEW);
            view.setDataAndType(source, mime);
            view.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            view.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(view);
            finish();
        } catch (Exception missing) {
            message.setText("مفيش مشغل على الجهاز يقدر يفتح الملف ده.");
        }
    }

    private void saveBreakpoint() {
        if (player == null) {
            return;
        }
        try {
            long current = Math.max(0L, player.getCurrentPosition());
            long duration = player.getDuration();
            if (duration > 0L && current >= (long) (duration * 0.95)) {
                position = 0L;
                if (prefs != null && sourceKey != null) {
                    prefs.edit().remove(sourceKey).apply();
                }
            } else {
                position = current;
                if (prefs != null && sourceKey != null) {
                    prefs.edit().putLong(sourceKey, position).apply();
                }
            }
        } catch (RuntimeException ignored) {
            // Keep last known position.
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (player != null) {
            saveBreakpoint();
            wasPlaying = player.getPlayWhenReady();
            player.pause();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (player != null) {
            if (position > 0L) {
                player.seekTo(position);
            }
            if (wasPlaying) {
                player.play();
            }
        }
    }

    @Override
    protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        saveBreakpoint();
        state.putLong(STATE_POSITION, position);
        state.putBoolean(STATE_PLAYING, wasPlaying);
    }

    @Override
    protected void onDestroy() {
        if (player != null) {
            saveBreakpoint();
            if (playerView != null) {
                playerView.setPlayer(null);
            }
            player.release();
            player = null;
        }
        super.onDestroy();
    }
}
