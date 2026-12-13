package com.intruderguard.app;

import android.content.Context;
import android.view.View;

import org.json.JSONObject;

abstract class Screen {
    final MainActivity a;
    View root;

    Screen(MainActivity a) { this.a = a; }

    Context ctx() { return a; }
    abstract View build();
    void onShow() {}
    void onHide() {}
    void onState(JSONObject s) {}
}
