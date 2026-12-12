package com.voxellive.independent

import android.content.Context
import java.io.File
import java.io.FileOutputStream
import java.util.zip.ZipInputStream

internal data class RuntimePaths(
    val runtimeDirectory: File,
    val dependenciesDirectory: File,
    val dataDirectory: File
)

internal object RuntimePayload {
    private const val PAYLOAD_VERSION = "voxel-payload-3.3.0"
    private const val APP_ARCHIVE = "voxel_payload/app.imy"
    private const val DEPENDENCIES_ARCHIVE = "voxel_payload/requirements-common.imy"

    fun prepare(context: Context): RuntimePaths {
        val runtime = File(context.filesDir, "voxel_runtime/$PAYLOAD_VERSION")
        val dependencies = File(context.filesDir, "voxel_dependencies/$PAYLOAD_VERSION")
        val data = File(context.filesDir, "voxellive-data")
        val marker = File(context.filesDir, "voxel_payload_version.txt")

        data.mkdirs()
        val ready = marker.isFile && marker.readText().trim() == PAYLOAD_VERSION &&
            File(runtime, "server.pyc").isFile &&
            File(runtime, "web/index.html").isFile &&
            File(runtime, "web/app.js").isFile &&
            File(runtime, "web/style.css").isFile &&
            File(dependencies, "pydantic_core/_pydantic_core.cpython-314-aarch64-linux-android.so").isFile

        if (!ready) {
            // Only replace bundled runtime files. Never delete the user's local profile/data.
            deleteRecursively(runtime)
            deleteRecursively(dependencies)
            runtime.mkdirs()
            dependencies.mkdirs()
            extractAssetZip(context, APP_ARCHIVE, runtime)
            extractAssetZip(context, DEPENDENCIES_ARCHIVE, dependencies)

            check(File(runtime, "server.pyc").isFile) { "Backend server.pyc tidak ditemukan." }
            check(File(runtime, "web/index.html").isFile) { "Dashboard index.html tidak ditemukan." }
            check(File(dependencies, "pydantic_core/_pydantic_core.cpython-314-aarch64-linux-android.so").isFile) {
                "Paket Python pydantic-core untuk arm64 tidak ditemukan."
            }
            marker.writeText(PAYLOAD_VERSION)
        }

        return RuntimePaths(runtime, dependencies, data)
    }

    private fun extractAssetZip(context: Context, assetName: String, destination: File) {
        context.assets.open(assetName).use { raw ->
            ZipInputStream(raw).use { zip ->
                while (true) {
                    val entry = zip.nextEntry ?: break
                    val output = File(destination, entry.name)
                    val base = destination.canonicalFile
                    val canonicalOutput = output.canonicalFile
                    require(canonicalOutput.path == base.path || canonicalOutput.path.startsWith(base.path + File.separator)) {
                        "Path arsip tidak valid: ${entry.name}"
                    }

                    if (entry.isDirectory) {
                        output.mkdirs()
                    } else {
                        output.parentFile?.mkdirs()
                        FileOutputStream(output).use { target -> zip.copyTo(target) }
                    }
                    zip.closeEntry()
                }
            }
        }
    }

    private fun deleteRecursively(file: File) {
        if (!file.exists()) return
        if (file.isDirectory) file.listFiles()?.forEach(::deleteRecursively)
        file.delete()
    }
}
