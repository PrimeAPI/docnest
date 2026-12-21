# kotlinx.serialization: keep generated serializers of the API models
-keepattributes *Annotation*, InnerClasses
-keep,includedescriptorclasses class app.docnest.android.**$$serializer { *; }
-keepclassmembers class app.docnest.android.** { *** Companion; }
-keepclasseswithmembers class app.docnest.android.** { kotlinx.serialization.KSerializer serializer(...); }
-dontwarn okhttp3.internal.platform.**
-dontwarn org.conscrypt.**
-dontwarn org.bouncycastle.**
-dontwarn org.openjsse.**
