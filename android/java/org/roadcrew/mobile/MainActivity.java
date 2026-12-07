package org.roadcrew.mobile;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.location.Location;
import android.location.LocationListener;
import android.location.LocationManager;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.Settings;
import android.text.InputType;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.net.IDN;
import java.net.URI;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;

public final class MainActivity extends Activity implements LocationListener {
  private static final int GPS = 21, MIC = 22;
  private static final int NAVY = Color.rgb(16,30,53);
  private final Handler handler = new Handler(Looper.getMainLooper());
  private WebView view;
  private String origin;
  private LocationManager location;
  private PermissionRequest pendingMic;
  private boolean tracking, active, pendingLocation, showGpsSettings;
  private Location best;
  private final Runnable tick = new Runnable() {
    public void run() {
      if (!tracking || !active) return;
      if (best != null && age(best) <= 45000) sendFix(best);
      handler.postDelayed(this, 15000);
    }
  };

  @Override public void onCreate(Bundle b) {
    super.onCreate(b);
    getWindow().setStatusBarColor(NAVY); getWindow().setNavigationBarColor(NAVY);
    location = (LocationManager)getSystemService(LOCATION_SERVICE);
    String saved = getPreferences(MODE_PRIVATE).getString("origin", "");
    if (saved.isEmpty()) placeholder(); else open(saved, null);
  }

  private void placeholder() {
    LinearLayout l = new LinearLayout(this); l.setOrientation(1); l.setBackgroundColor(NAVY);
    int p = (int)(24*getResources().getDisplayMetrics().density); l.setPadding(p,p,p,p);
    TextView headline = new TextView(this); headline.setText("Road Crew"); headline.setTextColor(Color.WHITE); headline.setTextSize(34); l.addView(headline);
    TextView sub = new TextView(this); sub.setText("Join your crew on the road."); sub.setTextColor(Color.LTGRAY); l.addView(sub);
    android.widget.Button start = new android.widget.Button(this); start.setText("Connect to convoy server"); start.setOnClickListener(v -> chooseServer()); l.addView(start);
    setContentView(l);
  }

  private void chooseServer() {
    EditText value = new EditText(this); value.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_URI);
    value.setSingleLine(true); value.setHint("https://your-convoy-host"); if(origin!=null)value.setText(origin);
    LinearLayout box = new LinearLayout(this); int p=(int)(20*getResources().getDisplayMetrics().density);box.setPadding(p,0,p,0);
    box.addView(value,new LinearLayout.LayoutParams(-1,-2));
    AlertDialog dlg = new AlertDialog.Builder(this).setTitle("Connect to Road Crew")
      .setMessage("Paste your convoy server's HTTPS address or an invite link. Use only a host you trust.")
      .setView(box).setNegativeButton("Cancel",null).setPositiveButton("Connect",null).create();
    dlg.setOnShowListener(i -> dlg.getButton(-1).setOnClickListener(b -> {
      try {
        URI u=new URI(value.getText().toString().trim());
        if(!"https".equalsIgnoreCase(u.getScheme()) || u.getHost()==null || u.getUserInfo()!=null ||
          (u.getPort()!=-1 && (u.getPort()==0||u.getPort()>65535)) || u.getRawQuery()!=null ||
          (u.getPath()!=null&&!u.getPath().isEmpty()&&!"/".equals(u.getPath()))) throw new IllegalArgumentException();
        String host=IDN.toASCII(u.getHost()).toLowerCase(Locale.ROOT);
        if(!host.matches("[a-z0-9.-]+")||!host.contains("."))throw new IllegalArgumentException();
        String url="https://"+host+(u.getPort()==-1||u.getPort()==443?"":":"+u.getPort());
        String fragment=u.getRawFragment();
        if(fragment!=null&&!fragment.matches("join=[A-Z2-9]{20,64}"))throw new IllegalArgumentException();
        dlg.dismiss(); open(url,fragment);
      } catch(Exception ex) {value.setError("Enter a valid HTTPS server or Road Crew invite.");}
    }));
    dlg.show();
  }

  private boolean same(Uri u) {
    return origin!=null && "https".equalsIgnoreCase(u.getScheme()) && u.getUserInfo()==null &&
      origin.equalsIgnoreCase("https://"+u.getHost()+((u.getPort()==-1||u.getPort()==443)?"":":"+u.getPort()));
  }

  private void open(String url,String fragment) {
    stop(true);
    if(pendingMic!=null){pendingMic.deny();pendingMic=null;}
    if(view!=null){view.removeJavascriptInterface("RoadCrewAndroid");view.destroy();}
    origin=url; getPreferences(MODE_PRIVATE).edit().putString("origin",url).apply();
    view=new WebView(this); view.setBackgroundColor(NAVY);
    view.setImportantForAutofill(android.view.View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
    WebSettings s=view.getSettings();s.setJavaScriptEnabled(true);s.setDomStorageEnabled(true);s.setGeolocationEnabled(false);
    s.setAllowContentAccess(false);s.setAllowFileAccess(false);s.setAllowFileAccessFromFileURLs(false);s.setAllowUniversalAccessFromFileURLs(false);
    s.setJavaScriptCanOpenWindowsAutomatically(false);s.setSupportMultipleWindows(false);s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
    s.setSafeBrowsingEnabled(true);
    CookieManager.getInstance().setAcceptThirdPartyCookies(view,false);
    view.addJavascriptInterface(new Bridge(),"RoadCrewAndroid");
    view.setWebViewClient(new WebViewClient(){
      @Override public boolean shouldOverrideUrlLoading(WebView w,WebResourceRequest r){
        Uri u=r.getUrl();
        return !(r.isForMainFrame()&&same(u)&&"/".equals(u.getPath())&&u.getQuery()==null);
      }
      @Override public WebResourceResponse shouldInterceptRequest(WebView w,WebResourceRequest r){
        Uri u=r.getUrl(); String p=u.getPath();
        if(same(u)&&("GET".equals(r.getMethod())) && ("/".equals(p)||"/app.js".equals(p)||"/app.css".equals(p))){
          String file="/".equals(p)?"index.html":p.substring(1);
          String mime="/".equals(p)?"text/html":"/app.js".equals(p)?"text/javascript":"text/css";
          try {
            Map<String,String> h=new HashMap<>();h.put("Cache-Control","no-store");h.put("X-Content-Type-Options","nosniff");
            h.put("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' https://tile.openstreetmap.org; connect-src 'self'; media-src 'self' blob:; frame-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'");
            h.put("Referrer-Policy", "strict-origin-when-cross-origin");
            return new WebResourceResponse(mime,"UTF-8",200,"OK",h,getAssets().open("web/"+file));
          } catch(Exception ignored){return blocked();}
        }
        if(!r.isForMainFrame() && same(u) && p!=null && p.matches("/(?:healthz|api/(?:version|create|join|[A-Z2-9]{24}/[a-z]+(?:/[A-Za-z0-9_-]{16})?))") &&
             ("POST".equals(r.getMethod())||"GET".equals(r.getMethod())))return null;
        if(!r.isForMainFrame() && "https".equals(u.getScheme()) && "tile.openstreetmap.org".equalsIgnoreCase(u.getHost()) &&
           "GET".equals(r.getMethod()) && p!=null && p.matches("/[0-9]+/[0-9]+/[0-9]+\\.png"))return null;
        return blocked();
      }
      @Override public void onReceivedError(WebView w, WebResourceRequest r,WebResourceError e){
        if(r.isForMainFrame() && w==view) new AlertDialog.Builder(MainActivity.this).setTitle("Can't open Road Crew").setMessage("Check your HTTPS address and connection. The app never overrides certificate errors.").setPositiveButton("Change server",(d,i)->chooseServer()).setNegativeButton("Close",null).show();
      }
    });
    view.setWebChromeClient(new WebChromeClient(){
      @Override public boolean onJsAlert(WebView w,String u,String msg,android.webkit.JsResult result) {return false;}
      @Override public void onPermissionRequest(PermissionRequest req){
        runOnUiThread(() -> {
          String[] wanted=req.getResources();
          if(!active||!same(req.getOrigin())||wanted.length!=1||!PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(wanted[0])){req.deny();return;}
          if(checkSelfPermission(Manifest.permission.RECORD_AUDIO)==PackageManager.PERMISSION_GRANTED){req.grant(wanted);return;}
          if(pendingMic!=null){req.deny();return;}
          pendingMic=req;requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO},MIC);
        });
      }
      @Override public void onPermissionRequestCanceled(PermissionRequest req){if(pendingMic==req)pendingMic=null;}
    });
    setContentView(view,new ViewGroup.LayoutParams(-1,-1));
    view.loadUrl(origin+"/"+(fragment==null?"":"#"+fragment));
  }

  private static WebResourceResponse blocked(){
    return new WebResourceResponse("text/plain","UTF-8",403,"Blocked",java.util.Collections.emptyMap(),new ByteArrayInputStream(new byte[0]));
  }
  private final class Bridge {
    @JavascriptInterface public void startLocation(){runOnUiThread(()->{
      if(!active||tracking)return;
      if(checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)!=PackageManager.PERMISSION_GRANTED){
        if(pendingLocation)return;
        pendingLocation=true;
        requestPermissions(new String[]{Manifest.permission.ACCESS_COARSE_LOCATION,Manifest.permission.ACCESS_FINE_LOCATION},GPS);
      } else start();
    });}
    @JavascriptInterface public void stopLocation(){runOnUiThread(()->{pendingLocation=false;stop(false);});}
    @JavascriptInterface public void serverSettings(){runOnUiThread(()->{if(active)chooseServer();});}
    @JavascriptInterface public void openMeeting(String destination){runOnUiThread(()->{
      if(!active||destination==null||destination.length()>150||destination.trim().isEmpty())return;
      try{startActivity(new Intent(Intent.ACTION_VIEW,Uri.parse("geo:0,0?q="+Uri.encode(destination))));}
      catch(Exception ignored){}
    });}
  }
  @Override public void onRequestPermissionsResult(int code,String[] p,int[] grant){
    super.onRequestPermissionsResult(code,p,grant);
    if(code==GPS){
      if(checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)==PackageManager.PERMISSION_GRANTED) {
        if(active){pendingLocation=false;start();}
      } else {
        pendingLocation=false;
        event("gps-error","Precise location is off. In Android Settings, allow Precise location for Road Crew.");
      }
    }
    if(code==MIC&&pendingMic!=null){
      PermissionRequest req=pendingMic;pendingMic=null;
      if(same(req.getOrigin())&&checkSelfPermission(Manifest.permission.RECORD_AUDIO)==PackageManager.PERMISSION_GRANTED)req.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE});else req.deny();
    }
  }
  private boolean providerAvailable(){
    if(location==null)return false;
    if(android.os.Build.VERSION.SDK_INT>=28)return location.isLocationEnabled();
    return location.isProviderEnabled(LocationManager.GPS_PROVIDER)||location.isProviderEnabled(LocationManager.NETWORK_PROVIDER);
  }
  private void start(){
    if(!active||tracking)return;
    if(!providerAvailable()){
      event("gps-error","Android location is off. Turn it on and try again.");
      if(!showGpsSettings) {
        showGpsSettings=true;
        new AlertDialog.Builder(this).setTitle("Android location is off").setPositiveButton("Open settings",(d,i)->startActivity(new Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS))).setNegativeButton("Cancel",null).setOnDismissListener(d->showGpsSettings=false).show();
      }
      return;
    }
    best=null;tracking=true;
    boolean registered=false;
    for(String provider:new String[]{LocationManager.GPS_PROVIDER,LocationManager.NETWORK_PROVIDER}){
      try{
        if(!location.isProviderEnabled(provider))continue;
        location.requestLocationUpdates(provider,2500,0,this,Looper.getMainLooper());registered=true;
        Location old=location.getLastKnownLocation(provider);if(old!=null&&age(old)<=15000)onLocationChanged(old);
      }catch(IllegalArgumentException|SecurityException ignored){}
    }
    if(!registered){stop(false);event("gps-error","No location provider is available. Check Android location settings.");return;}
    getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    handler.postDelayed(tick,15000);
  }
  private void stop(boolean tellPage){
    if(!tracking)return;
    tracking=false;handler.removeCallbacks(tick);best=null;
    try{location.removeUpdates(this);}catch(Exception ignored){}
    getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    if(tellPage)event("gps-paused","Sharing stopped because the app went into the background.");
  }
  private static long age(Location l){return Math.max(0,(SystemClock.elapsedRealtimeNanos()-l.getElapsedRealtimeNanos())/1000000L);}
  @Override public void onLocationChanged(Location l) {
    if(!active||!tracking||l==null||age(l)>45000||!l.hasAccuracy())return;
    if(best!=null&&age(best)<15000&&l.getAccuracy()>Math.max(45,best.getAccuracy()*2.2)){return;}
    best=l;sendFix(l);
  }
  @Override public void onProviderEnabled(String provider){}
  @Override public void onProviderDisabled(String provider){if(!providerAvailable()){stop(false);event("gps-error","Android location was turned off.");}}
  @Override public void onStatusChanged(String provider,int status,Bundle extras){}
  private void sendFix(Location l){
    try{
      JSONObject j=new JSONObject();j.put("lat",l.getLatitude());j.put("lng",l.getLongitude());j.put("accuracy",l.getAccuracy());j.put("speed",l.hasSpeed()?l.getSpeed():JSONObject.NULL);j.put("fixAt",System.currentTimeMillis()-age(l));
      if(view!=null)view.evaluateJavascript("window.roadCrewNativeFix&&window.roadCrewNativeFix("+j.toString()+")",null);
    }catch(Exception ignored){}
  }
  private void event(String kind,String msg){
    if(view!=null)view.evaluateJavascript("window.roadCrewNativeEvent&&window.roadCrewNativeEvent("+JSONObject.quote(kind)+","+JSONObject.quote(msg)+")",null);
  }
  @Override protected void onResume(){super.onResume();active=true;if(view!=null)view.onResume();if(pendingLocation&&checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)==PackageManager.PERMISSION_GRANTED){pendingLocation=false;start();}}
  @Override protected void onPause(){active=false;stop(true);if(view!=null)view.onPause();super.onPause();}
  @Override protected void onDestroy(){stop(false);if(pendingMic!=null){pendingMic.deny();pendingMic=null;}if(view!=null){view.removeJavascriptInterface("RoadCrewAndroid");view.destroy();view=null;}super.onDestroy();}
}
