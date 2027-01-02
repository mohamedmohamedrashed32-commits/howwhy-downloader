package com.nazel.downloader;

import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;

import okhttp3.Call;
import okhttp3.ConnectionPool;
import okhttp3.Cookie;
import okhttp3.CookieJar;
import okhttp3.HttpUrl;
import okhttp3.Interceptor;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.Response;
import okhttp3.ResponseBody;

/**
 * Lightweight OkHttp3 stream adapter for {@link NativeDownloader}.
 *
 * <p>Uses a shared connection pool, automatic CookieJar across HTTPS redirects,
 * retry on connection failure, and refuses HTTPS-to-HTTP downgrades.
 */
final class OkHttpStream {

    private static final int TIMEOUT_SECONDS = 30;
    private static final Map<String, List<Cookie>> COOKIE_STORE =
            new ConcurrentHashMap<String, List<Cookie>>();

    private static final CookieJar SHARED_COOKIE_JAR = new CookieJar() {
        @Override
        public void saveFromResponse(HttpUrl url, List<Cookie> cookies) {
            if (cookies == null || cookies.isEmpty()) {
                return;
            }
            COOKIE_STORE.put(url.host(), new ArrayList<Cookie>(cookies));
        }

        @Override
        public List<Cookie> loadForRequest(HttpUrl url) {
            if (!url.isHttps()) {
                return Collections.emptyList();
            }
            List<Cookie> saved = COOKIE_STORE.get(url.host());
            if (saved == null) {
                return Collections.emptyList();
            }
            long now = System.currentTimeMillis();
            List<Cookie> valid = new ArrayList<Cookie>();
            for (Cookie c : saved) {
                if (c.expiresAt() >= now) {
                    valid.add(c);
                }
            }
            return valid;
        }
    };

    private static final OkHttpClient CLIENT = new OkHttpClient.Builder()
            .connectionPool(new ConnectionPool(8, 5, TimeUnit.MINUTES))
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(TIMEOUT_SECONDS, TimeUnit.SECONDS)
            .writeTimeout(TIMEOUT_SECONDS, TimeUnit.SECONDS)
            .followRedirects(true)
            .followSslRedirects(true)
            .retryOnConnectionFailure(true)
            .cookieJar(SHARED_COOKIE_JAR)
            .addNetworkInterceptor(new Interceptor() {
                @Override
                public Response intercept(Chain chain) throws IOException {
                    Request req = chain.request();
                    Response res = chain.proceed(req);
                    if (req.isHttps()) {
                        String loc = res.header("Location");
                        if (loc != null && loc.regionMatches(true, 0, "http://", 0, 7)) {
                            res.close();
                            throw new IOException("redirect from https to http refused");
                        }
                    }
                    return res;
                }
            })
            .build();

    private final Call call;
    private final Response response;
    private final ResponseBody body;

    private OkHttpStream(Call call, Response response) {
        this.call = call;
        this.response = response;
        this.body = response.body();
    }

    static OkHttpStream open(String url, String range, String userAgent,
                             String referer, String cookie) throws IOException {
        Request.Builder builder = new Request.Builder()
                .url(url)
                .header("Accept-Encoding", "identity");
        if (userAgent != null && !userAgent.isEmpty()) {
            builder.header("User-Agent", userAgent);
        }
        if (referer != null && !referer.isEmpty()) {
            builder.header("Referer", referer);
        }
        if (cookie != null && !cookie.isEmpty()
                && url.regionMatches(true, 0, "https://", 0, 8)) {
            builder.header("Cookie", cookie);
        }
        if (range != null && !range.isEmpty()) {
            builder.header("Range", range);
        }
        Call call = CLIENT.newCall(builder.build());
        Response response = call.execute();
        return new OkHttpStream(call, response);
    }

    int getResponseCode() {
        return response.code();
    }

    String getHeaderField(String name) {
        return response.header(name);
    }

    InputStream getInputStream() throws IOException {
        if (body == null) {
            throw new IOException("empty response body");
        }
        return body.byteStream();
    }

    void disconnect() {
        try {
            if (body != null) {
                body.close();
            } else {
                response.close();
            }
        } catch (RuntimeException ignored) {
            // Best-effort close.
        }
        try {
            call.cancel();
        } catch (RuntimeException ignored) {
            // Best-effort cancel.
        }
    }
}
