/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.thermal

import android.app.AlertDialog
import android.content.Intent
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.graphics.drawable.Drawable
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.Editable
import android.text.TextWatcher
import android.util.Log
import android.util.LruCache
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.ImageView
import android.widget.ProgressBar
import android.widget.Switch
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.xiaomi.settings.R
import com.xiaomi.settings.thermal.ThermalController.ThermalProfile
import java.util.Locale
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

class PerAppThermalFragment : Fragment(R.layout.fragment_per_app_thermal) {
    data class AppEntry(
        val packageName: String,
        val label: String,
        val appInfo: ApplicationInfo,
        val isLauncher: Boolean,
        val profile: ThermalProfile?,
        val autoProfile: ThermalProfile?,
    )

    private val mainHandler = Handler(Looper.getMainLooper())
    private val iconCache = LruCache<String, Drawable>(ICON_CACHE_MAX_ENTRIES)

    private var loadExecutor: ExecutorService? = null
    private var iconExecutor: ExecutorService? = null
    private var activeDialog: AlertDialog? = null

    private var allApps: List<AppEntry> = emptyList()
    private var searchQuery: String = ""
    private var showSystemApps: Boolean = false

    private var masterRow: View? = null
    private var masterSwitch: Switch? = null
    private var searchInput: EditText? = null
    private var showSystemSwitch: Switch? = null
    private var resetAllButton: Button? = null
    private var loadingSpinner: ProgressBar? = null
    private var emptyView: TextView? = null
    private var recyclerView: RecyclerView? = null
    private var adapter: AppListAdapter? = null

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)

        if (savedInstanceState != null) {
            searchQuery = savedInstanceState.getString(STATE_SEARCH_QUERY, "")
            showSystemApps = savedInstanceState.getBoolean(STATE_SHOW_SYSTEM, false)
        }

        val context = requireContext()
        val thermalSupported = ThermalController.isSupported()
        val appContext = context.applicationContext

        masterRow = view.findViewById(R.id.per_app_master_row)
        masterSwitch = view.findViewById(R.id.per_app_master_switch)
        searchInput = view.findViewById(R.id.per_app_search)
        showSystemSwitch = view.findViewById(R.id.per_app_show_system)
        resetAllButton = view.findViewById(R.id.per_app_reset_all)
        loadingSpinner = view.findViewById(R.id.per_app_loading)
        emptyView = view.findViewById(R.id.per_app_empty)
        recyclerView = view.findViewById(R.id.per_app_recycler)

        masterSwitch?.apply {
            isEnabled = thermalSupported
            isChecked = ThermalController.isPerAppEnabled(context)
            setOnCheckedChangeListener { _, checked ->
                ThermalController.setPerAppEnabled(requireContext(), checked)
                updateControlsEnabled(checked && thermalSupported)
            }
        }

        masterRow?.setOnClickListener {
            masterSwitch?.let { sw ->
                if (sw.isEnabled) sw.toggle()
            }
        }

        showSystemSwitch?.apply {
            isChecked = showSystemApps
            setOnCheckedChangeListener { _, checked ->
                showSystemApps = checked
                applyFilter()
            }
        }

        searchInput?.apply {
            if (searchQuery.isNotEmpty()) {
                setText(searchQuery)
                setSelection(searchQuery.length)
            }
            addTextChangedListener(
                object : TextWatcher {
                    override fun beforeTextChanged(
                        s: CharSequence?,
                        start: Int,
                        count: Int,
                        after: Int,
                    ) {}

                    override fun onTextChanged(
                        s: CharSequence?,
                        start: Int,
                        before: Int,
                        count: Int,
                    ) {
                        searchQuery = s?.toString()?.trim().orEmpty()
                        applyFilter()
                    }

                    override fun afterTextChanged(s: Editable?) {}
                }
            )
        }

        resetAllButton?.setOnClickListener { confirmResetAll() }

        iconExecutor?.shutdownNow()
        val iconsExec = Executors.newSingleThreadExecutor()
        iconExecutor = iconsExec

        val pm = appContext.packageManager
        val listAdapter =
            AppListAdapter(
                pm = pm,
                defaultIcon = pm.defaultActivityIcon,
                iconCache = iconCache,
                iconExecutor = iconsExec,
                mainHandler = mainHandler,
                onClick = { entry -> showProfilePicker(entry) },
            )
        adapter = listAdapter
        recyclerView?.apply {
            layoutManager = LinearLayoutManager(context)
            adapter = listAdapter
        }

        updateControlsEnabled((masterSwitch?.isChecked == true) && thermalSupported)
        loadInstalledApps()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putString(STATE_SEARCH_QUERY, searchQuery)
        outState.putBoolean(STATE_SHOW_SYSTEM, showSystemApps)
    }

    override fun onDestroyView() {
        activeDialog?.dismiss()
        activeDialog = null
        loadExecutor?.shutdownNow()
        loadExecutor = null
        iconExecutor?.shutdownNow()
        iconExecutor = null
        mainHandler.removeCallbacksAndMessages(null)
        allApps = emptyList()
        iconCache.evictAll()
        recyclerView?.adapter = null
        adapter = null
        masterRow = null
        masterSwitch = null
        searchInput = null
        showSystemSwitch = null
        resetAllButton = null
        loadingSpinner = null
        emptyView = null
        recyclerView = null
        super.onDestroyView()
    }

    private fun updateControlsEnabled(enabled: Boolean) {
        recyclerView?.alpha = if (enabled) 1.0f else 0.5f
        resetAllButton?.isEnabled = allApps.any { it.profile != null }
    }

    private fun loadInstalledApps() {
        val appContext = requireContext().applicationContext
        loadingSpinner?.visibility = View.VISIBLE
        emptyView?.visibility = View.GONE
        recyclerView?.visibility = View.GONE

        loadExecutor?.shutdownNow()
        val executor = Executors.newSingleThreadExecutor()
        loadExecutor = executor
        executor.execute {
            val entries =
                try {
                    val pm = appContext.packageManager
                    val assigned = ThermalController.getAllAppProfiles(appContext)
                    val launcherIntent =
                        Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
                    val launcherPkgs =
                        pm.queryIntentActivities(
                                launcherIntent,
                                PackageManager.ResolveInfoFlags.of(0L),
                            )
                            .mapNotNull { it.activityInfo?.packageName }
                            .toSet()

                    val installed =
                        pm.getInstalledApplications(PackageManager.ApplicationInfoFlags.of(0L))
                    ThermalController.prunePackages(
                        appContext,
                        installed.map { it.packageName }.toSet(),
                    )
                    installed
                        .asSequence()
                        .filter { it.packageName != appContext.packageName }
                        .map { info ->
                            val label =
                                runCatching { pm.getApplicationLabel(info).toString() }
                                    .getOrDefault(info.packageName)
                            AppEntry(
                                packageName = info.packageName,
                                label = label,
                                appInfo = info,
                                isLauncher = info.packageName in launcherPkgs,
                                profile = assigned[info.packageName],
                                autoProfile =
                                    ThermalController.getAutoProfile(appContext, info.packageName),
                            )
                        }
                        .toList()
                } catch (e: Exception) {
                    Log.e(TAG, "Failed to load installed applications", e)
                    emptyList()
                }

            mainHandler.post {
                if (!isAdded || view == null) return@post
                allApps = entries
                loadingSpinner?.visibility = View.GONE
                applyFilter()
            }
        }
    }

    private fun applyFilter() {
        val query = searchQuery.lowercase(Locale.ROOT)
        val filtered =
            allApps
                .asSequence()
                .filter { entry ->
                    showSystemApps || entry.isLauncher || entry.profile != null
                }
                .filter { entry ->
                    query.isEmpty() ||
                        entry.label.lowercase(Locale.ROOT).contains(query) ||
                        entry.packageName.lowercase(Locale.ROOT).contains(query)
                }
                .sortedWith(
                    compareByDescending<AppEntry> { it.profile != null }
                        .thenBy(String.CASE_INSENSITIVE_ORDER) { it.label }
                )
                .toList()

        adapter?.submitList(filtered)
        val hasItems = filtered.isNotEmpty()
        recyclerView?.visibility = if (hasItems) View.VISIBLE else View.GONE
        emptyView?.visibility = if (hasItems) View.GONE else View.VISIBLE
        resetAllButton?.isEnabled = allApps.any { it.profile != null }
    }

    private fun showProfilePicker(entry: AppEntry) {
        val context = context ?: return
        val profiles = ThermalProfile.entries
        val defaultLabel =
            entry.autoProfile?.let {
                getString(R.string.thermal_profile_auto_format, getString(it.labelRes))
            } ?: getString(R.string.thermal_profile_follow_global)
        val labels =
            Array(profiles.size + 1) { idx ->
                if (idx == 0) {
                    defaultLabel
                } else {
                    getString(profiles[idx - 1].labelRes)
                }
            }
        val currentIdx =
            if (entry.profile == null) 0 else profiles.indexOf(entry.profile) + 1

        activeDialog?.dismiss()
        activeDialog =
            AlertDialog.Builder(context)
                .setTitle(entry.label)
                .setSingleChoiceItems(labels, currentIdx) { dialog, which ->
                    val selected = if (which == 0) null else profiles[which - 1]
                    ThermalController.setAppProfile(context, entry.packageName, selected)
                    allApps =
                        allApps.map {
                            if (it.packageName == entry.packageName) {
                                it.copy(profile = selected)
                            } else {
                                it
                            }
                        }
                    applyFilter()
                    dialog.dismiss()
                }
                .setNegativeButton(android.R.string.cancel, null)
                .setOnDismissListener { activeDialog = null }
                .show()
    }

    private fun confirmResetAll() {
        val context = context ?: return
        activeDialog?.dismiss()
        activeDialog =
            AlertDialog.Builder(context)
                .setTitle(R.string.per_app_thermal_reset_title)
                .setMessage(R.string.per_app_thermal_reset_message)
                .setPositiveButton(R.string.per_app_thermal_reset_all) { _, _ ->
                    ThermalController.clearAllAppProfiles(context)
                    allApps =
                        allApps.map { if (it.profile != null) it.copy(profile = null) else it }
                    applyFilter()
                }
                .setNegativeButton(android.R.string.cancel, null)
                .setOnDismissListener { activeDialog = null }
                .show()
    }

    private class AppListAdapter(
        private val pm: PackageManager,
        private val defaultIcon: Drawable,
        private val iconCache: LruCache<String, Drawable>,
        private val iconExecutor: ExecutorService,
        private val mainHandler: Handler,
        private val onClick: (AppEntry) -> Unit,
    ) : ListAdapter<AppEntry, AppListAdapter.ViewHolder>(DIFF_CALLBACK) {
        class ViewHolder(view: View) : RecyclerView.ViewHolder(view) {
            val icon: ImageView = view.findViewById(R.id.app_icon)
            val label: TextView = view.findViewById(R.id.app_label)
            val pkg: TextView = view.findViewById(R.id.app_package)
            val badge: TextView = view.findViewById(R.id.app_profile_badge)
        }

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): ViewHolder {
            val view =
                LayoutInflater.from(parent.context)
                    .inflate(R.layout.item_per_app_thermal, parent, false)
            return ViewHolder(view)
        }

        override fun onBindViewHolder(holder: ViewHolder, position: Int) {
            val item = getItem(position)
            val ctx = holder.itemView.context
            bindIcon(holder.icon, item)
            holder.label.text = item.label
            holder.pkg.text = item.packageName
            if (item.profile != null) {
                holder.badge.text = ctx.getString(item.profile.labelRes)
                holder.badge.setBackgroundResource(R.drawable.bg_profile_pill)
                holder.badge.setTextColor(
                    ctx.getColor(R.color.settingslib_materialColorOnPrimaryContainer)
                )
            } else if (item.autoProfile != null) {
                holder.badge.text =
                    ctx.getString(
                        R.string.thermal_profile_auto_format,
                        ctx.getString(item.autoProfile.labelRes),
                    )
                holder.badge.background = null
                holder.badge.setTextColor(
                    ctx.getColor(R.color.settingslib_materialColorOnSurfaceVariant)
                )
            } else {
                holder.badge.text = ctx.getString(R.string.thermal_profile_follow_global)
                holder.badge.background = null
                holder.badge.setTextColor(
                    ctx.getColor(R.color.settingslib_materialColorOnSurfaceVariant)
                )
            }
            holder.itemView.setOnClickListener { onClick(item) }
        }

        private fun bindIcon(iconView: ImageView, item: AppEntry) {
            val pkgName = item.packageName
            iconView.tag = pkgName
            val cached = synchronized(iconCache) { iconCache.get(pkgName) }
            if (cached != null) {
                iconView.setImageDrawable(cached)
                return
            }
            iconView.setImageDrawable(defaultIcon)
            if (iconExecutor.isShutdown) return
            runCatching {
                iconExecutor.execute {
                    if (iconExecutor.isShutdown) return@execute
                    val loaded =
                        runCatching { pm.getApplicationIcon(item.appInfo) }
                            .getOrDefault(defaultIcon)
                    if (iconExecutor.isShutdown) return@execute
                    iconCache.put(pkgName, loaded)
                    mainHandler.post {
                        if (iconView.tag == pkgName) {
                            iconView.setImageDrawable(loaded)
                        }
                    }
                }
            }
        }

        companion object {
            private val DIFF_CALLBACK =
                object : DiffUtil.ItemCallback<AppEntry>() {
                    override fun areItemsTheSame(oldItem: AppEntry, newItem: AppEntry): Boolean =
                        oldItem.packageName == newItem.packageName

                    override fun areContentsTheSame(oldItem: AppEntry, newItem: AppEntry): Boolean =
                        oldItem.label == newItem.label &&
                            oldItem.profile == newItem.profile &&
                            oldItem.autoProfile == newItem.autoProfile
                }
        }
    }

    companion object {
        private const val TAG = "PerAppThermalFragment"
        private const val ICON_CACHE_MAX_ENTRIES = 64
        private const val STATE_SEARCH_QUERY = "search_query"
        private const val STATE_SHOW_SYSTEM = "show_system_apps"
    }
}
