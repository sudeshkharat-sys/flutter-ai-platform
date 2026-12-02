package __PACKAGE__

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.ImageFormat
import android.graphics.SurfaceTexture
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.hardware.camera2.params.OutputConfiguration
import android.hardware.camera2.params.SessionConfiguration
import android.media.ImageReader
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.Looper
import android.view.Surface
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.io.File

// Camera diagnostic: lists every camera id Android shows (and tries hidden ones), what each one can do,
// and takes a test photo from a chosen camera or physical sensor.
class MainActivity : FlutterActivity() {
    private var pendingPermission: MethodChannel.Result? = null

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "camera_diag")
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "requestPermission" -> requestPermission(result)
                    "listCameras" -> {
                        try {
                            result.success(listCameras())
                        } catch (e: Exception) {
                            result.error("list_failed", e.toString(), null)
                        }
                    }
                    "capture" -> capture(call.argument<String>("id") ?: "", call.argument<String>("physicalId"), result)
                    else -> result.notImplemented()
                }
            }
    }

    // ---------- permission ----------

    private fun requestPermission(result: MethodChannel.Result) {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            result.success(true)
            return
        }
        pendingPermission = result
        ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.CAMERA), 77)
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == 77) {
            pendingPermission?.success(grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED)
            pendingPermission = null
        }
    }

    // ---------- list every camera ----------

    private val capabilityNames = mapOf(
        0 to "BACKWARD_COMPATIBLE", 1 to "MANUAL_SENSOR", 2 to "MANUAL_POST_PROCESSING", 3 to "RAW",
        4 to "PRIVATE_REPROCESSING", 5 to "READ_SENSOR_SETTINGS", 6 to "BURST_CAPTURE", 7 to "YUV_REPROCESSING",
        8 to "DEPTH_OUTPUT", 9 to "CONSTRAINED_HIGH_SPEED_VIDEO", 10 to "MOTION_TRACKING",
        11 to "LOGICAL_MULTI_CAMERA", 12 to "MONOCHROME", 13 to "SECURE_IMAGE_DATA", 14 to "SYSTEM_CAMERA",
        15 to "OFFLINE_PROCESSING", 16 to "ULTRA_HIGH_RESOLUTION_SENSOR"
    )
    private val colorNames = mapOf(0 to "RGGB", 1 to "GRBG", 2 to "GBRG", 3 to "BGGR", 4 to "RGB", 5 to "MONO (black and white sensor)", 6 to "NIR (infrared)")
    private val effectNames = mapOf(0 to "off", 1 to "mono", 2 to "negative", 3 to "solarize", 4 to "sepia", 5 to "posterize", 6 to "whiteboard", 7 to "blackboard", 8 to "aqua")
    private val levelNames = mapOf(0 to "LIMITED", 1 to "FULL", 2 to "LEGACY", 3 to "LEVEL_3", 4 to "EXTERNAL")

    private fun listCameras(): List<Map<String, Any>> {
        val manager = getSystemService(Context.CAMERA_SERVICE) as CameraManager
        val official = manager.cameraIdList.toSet()
        // also try ids the phone does not list: some phones answer for hidden ones
        val ids = (official + (0..20).map { it.toString() }).toSortedSet(compareBy<String>({ it.toIntOrNull() ?: 999 }, { it }))
        val out = ArrayList<Map<String, Any>>()
        val described = HashSet<String>()
        for (id in ids) {
            val listed = official.contains(id)
            try {
                val c = manager.getCameraCharacteristics(id)
                out.add(describe(id, if (listed) "in the official list" else "HIDDEN id: not in the official list, but it answered", c))
                described.add(id)
            } catch (e: Exception) {
                if (listed) {
                    out.add(mapOf("id" to id, "available" to false, "physical" to emptyList<String>(),
                        "text" to "Camera id $id: listed, but cannot read it (${e.javaClass.simpleName}: ${e.message})"))
                }
                // an id that is neither listed nor readable is normal: skip it
            }
        }
        // the sensors inside a logical camera (they are often NOT in the official list): describe them too
        val physicalIds = out.flatMap { (it["physical"] as? List<*>)?.map { p -> p.toString() } ?: emptyList() }.toSortedSet()
        for (pid in physicalIds) {
            if (described.contains(pid)) continue
            try {
                val c = manager.getCameraCharacteristics(pid)
                val info = describe(pid, "physical sensor inside a logical camera (can only be used through it)", c)
                out.add(info + mapOf<String, Any>("physicalOnly" to true))
            } catch (e: Exception) {
                out.add(mapOf("id" to pid, "available" to false, "physical" to emptyList<String>(), "physicalOnly" to true,
                    "text" to "Physical sensor $pid: listed inside a camera, but its details cannot be read (${e.javaClass.simpleName}: ${e.message})"))
            }
        }
        return out
    }

    private fun describe(id: String, note: String, c: CameraCharacteristics): Map<String, Any> {
        val sb = StringBuilder()
        val facing = when (c.get(CameraCharacteristics.LENS_FACING)) { 0 -> "front"; 1 -> "back"; 2 -> "external"; else -> "?" }
        sb.append("Camera id $id  ($note)\n")
        sb.append("  facing: $facing\n")
        c.get(CameraCharacteristics.LENS_INFO_AVAILABLE_FOCAL_LENGTHS)?.let { sb.append("  focal length(s) mm: ${it.joinToString()}\n") }
        c.get(CameraCharacteristics.SENSOR_INFO_PIXEL_ARRAY_SIZE)?.let { sb.append("  sensor pixels: ${it.width} x ${it.height}\n") }
        c.get(CameraCharacteristics.SENSOR_INFO_PHYSICAL_SIZE)?.let { sb.append("  sensor size mm: ${it.width} x ${it.height}\n") }
        val cfa = c.get(CameraCharacteristics.SENSOR_INFO_COLOR_FILTER_ARRANGEMENT)
        sb.append("  sensor color filter: ${if (cfa == null) "?" else (colorNames[cfa] ?: cfa.toString())}\n")
        val caps = c.get(CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES)?.toList() ?: emptyList()
        sb.append("  capabilities: ${caps.joinToString { capabilityNames[it] ?: it.toString() }}\n")
        val level = c.get(CameraCharacteristics.INFO_SUPPORTED_HARDWARE_LEVEL)
        sb.append("  hardware level: ${if (level == null) "?" else (levelNames[level] ?: level.toString())}\n")
        val effects = c.get(CameraCharacteristics.CONTROL_AVAILABLE_EFFECTS)?.toList() ?: emptyList()
        sb.append("  color effects: ${effects.joinToString { effectNames[it] ?: it.toString() }}\n")
        val sizes = c.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)?.getOutputSizes(ImageFormat.JPEG)
        if (sizes != null && sizes.isNotEmpty()) {
            val biggest = sizes.maxByOrNull { it.width.toLong() * it.height }!!
            sb.append("  biggest JPEG: ${biggest.width} x ${biggest.height}\n")
        }
        var physical: List<String> = emptyList()
        if (Build.VERSION.SDK_INT >= 28) {
            physical = c.physicalCameraIds.toList().sorted()
            if (physical.isNotEmpty()) sb.append("  physical sensors inside this camera: ${physical.joinToString()}\n")
        }
        val isMono = cfa == 5 || caps.contains(12)
        if (isMono) sb.append("  >>> THIS CAMERA SAYS IT IS MONOCHROME <<<\n")
        return mapOf("id" to id, "available" to true, "mono" to isMono,
            "physical" to physical, "text" to sb.toString())
    }

    // ---------- test photo ----------

    private var thread: HandlerThread? = null

    private fun capture(id: String, physicalId: String?, result: MethodChannel.Result) {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            result.error("no_permission", "Camera permission is not granted", null)
            return
        }
        val t = HandlerThread("diag-camera").also { it.start() }
        thread = t
        val handler = Handler(t.looper)
        val main = Handler(Looper.getMainLooper())
        var finished = false
        var device: CameraDevice? = null
        var reader: ImageReader? = null
        var texture: SurfaceTexture? = null

        fun finish(path: String?, error: String?) {
            if (finished) return
            finished = true
            try { device?.close() } catch (e: Exception) { }
            try { reader?.close() } catch (e: Exception) { }
            try { texture?.release() } catch (e: Exception) { }
            t.quitSafely()
            main.post { if (path != null) result.success(path) else result.error("capture_failed", error, null) }
        }

        handler.postDelayed({ finish(null, "Timeout: no photo within 10 seconds") }, 10000)

        try {
            val manager = getSystemService(Context.CAMERA_SERVICE) as CameraManager
            var sizes = try {
                manager.getCameraCharacteristics(physicalId ?: id)
                    .get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)?.getOutputSizes(ImageFormat.JPEG)
            } catch (e: Exception) { null }
            if (sizes == null || sizes.isEmpty()) {      // fall back to the logical camera's sizes
                sizes = manager.getCameraCharacteristics(id)
                    .get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)?.getOutputSizes(ImageFormat.JPEG)
            }
            if (sizes == null || sizes.isEmpty()) {
                finish(null, "No JPEG size reported for this camera")
                return
            }
            // largest size that is not huge, so the test is quick
            val size = sizes.filter { it.width <= 2600 }.maxByOrNull { it.width.toLong() * it.height } ?: sizes.minByOrNull { it.width.toLong() * it.height }!!
            val r = ImageReader.newInstance(size.width, size.height, ImageFormat.JPEG, 2)
            reader = r
            val tex = SurfaceTexture(0)
            tex.setDefaultBufferSize(640, 480)
            texture = tex
            val previewSurface = Surface(tex)
            val jpegSurface = r.surface

            r.setOnImageAvailableListener({ rd ->
                val image = rd.acquireLatestImage()
                if (image != null) {
                    try {
                        val buf = image.planes[0].buffer
                        val bytes = ByteArray(buf.remaining())
                        buf.get(bytes)
                        val file = File(cacheDir, "diag_${id}_${physicalId ?: "main"}.jpg")
                        file.writeBytes(bytes)
                        finish(file.absolutePath, null)
                    } catch (e: Exception) {
                        finish(null, "Saving failed: $e")
                    } finally {
                        image.close()
                    }
                }
            }, handler)

            val sessionCallback = object : CameraCaptureSession.StateCallback() {
                override fun onConfigured(session: CameraCaptureSession) {
                    try {
                        val dev = device ?: return
                        val preview = dev.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW)
                        preview.addTarget(previewSurface)
                        session.setRepeatingRequest(preview.build(), null, handler)
                        // let exposure settle for about a second, then take the photo
                        handler.postDelayed({
                            try {
                                val still = dev.createCaptureRequest(CameraDevice.TEMPLATE_STILL_CAPTURE)
                                still.addTarget(jpegSurface)
                                session.capture(still.build(), null, handler)
                            } catch (e: Exception) {
                                finish(null, "Capture request failed: $e")
                            }
                        }, 1200)
                    } catch (e: Exception) {
                        finish(null, "Preview failed: $e")
                    }
                }

                override fun onConfigureFailed(session: CameraCaptureSession) {
                    finish(null, "This camera/sensor cannot be opened by an app (session configuration failed)")
                }
            }

            manager.openCamera(id, object : CameraDevice.StateCallback() {
                override fun onOpened(camera: CameraDevice) {
                    device = camera
                    try {
                        if (physicalId != null && Build.VERSION.SDK_INT >= 28) {
                            val previewConfig = OutputConfiguration(previewSurface)
                            previewConfig.setPhysicalCameraId(physicalId)
                            val jpegConfig = OutputConfiguration(jpegSurface)
                            jpegConfig.setPhysicalCameraId(physicalId)
                            val config = SessionConfiguration(SessionConfiguration.SESSION_REGULAR,
                                listOf(previewConfig, jpegConfig), ContextCompat.getMainExecutor(this@MainActivity), sessionCallback)
                            camera.createCaptureSession(config)
                        } else {
                            @Suppress("DEPRECATION")
                            camera.createCaptureSession(listOf(previewSurface, jpegSurface), sessionCallback, handler)
                        }
                    } catch (e: Exception) {
                        finish(null, "Session failed: $e")
                    }
                }

                override fun onDisconnected(camera: CameraDevice) {
                    finish(null, "Camera disconnected")
                }

                override fun onError(camera: CameraDevice, error: Int) {
                    finish(null, "Camera error code $error (the phone does not let this app open camera id $id)")
                }
            }, handler)
        } catch (e: Exception) {
            finish(null, "Cannot open camera id $id: ${e.javaClass.simpleName}: ${e.message}")
        }
    }
}
