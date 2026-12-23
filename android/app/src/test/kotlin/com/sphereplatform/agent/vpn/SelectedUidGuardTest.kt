package com.sphereplatform.agent.vpn

import java.io.File
import java.util.UUID
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28], manifest = Config.NONE)
class SelectedUidGuardTest {
    @get:Rule val temporary = TemporaryFolder()
    private val operation = UUID.fromString("5ac563ca-6408-4b83-a1ab-9c158d090274")
    private val apps = ResolvedAppSelection(listOf("org.example.game"), setOf(10002, 10003), "block")
    private val file get() = File(temporary.root, "guard.json")
    private fun denied(reason: String, block: suspend () -> Unit) = runBlocking {
        try { block(); fail("Mutation was accepted") } catch (error: VpnPreparationException) { assertEquals(reason, error.reason) }
    }
    @Test fun `different boot restores a blocked guard with all absence proofs before mutation`() = runBlocking {
        val before = "41029e4e-1ed6-4cd9-b9fb-3f759bbf45f8"
        val after = "f8740495-23fa-48b0-96f0-1ec49c3f4f1d"
        val journal = UidGuardJournal(file)
        journal.write(UidGuardRecord(operation.toString(), apps.uids.sorted(), 10001, "ALLOWED", "tun0", 7, bootId = before))
        var script = ""
        val guard = SelectedUidGuard(journal, GuardRootExecutor { text, _ ->
            script = text; assertEquals("INTENT", journal.read()!!.phase); assertEquals(after, journal.read()!!.bootId)
        }, { after })
        assertEquals("BLOCKED", guard.restoreAfterBoot(operation, apps, 10001).phase)
        assertTrue(script.contains("/proc/sys/kernel/random/boot_id")); assertTrue(script.contains(after))
        assertTrue(script.contains("test ! -e /sys/class/net/tun0/ifindex"))
        assertTrue(script.indexOf("iptables -w 2 -t filter -S") < script.indexOf("route add blackhole"))
        assertTrue(script.contains("ip6tables")); assertFalse(script.contains("-P "))
        assertFalse(script.contains("route del")); assertFalse(script.contains("-D OUTPUT"))
    }
    @Test fun `same boot unknown legacy or changed uid policy never auto restores`() = runBlocking {
        val before = "41029e4e-1ed6-4cd9-b9fb-3f759bbf45f8"
        val after = "f8740495-23fa-48b0-96f0-1ec49c3f4f1d"
        val baseline = UidGuardRecord(operation.toString(), apps.uids.sorted(), 10001, "BLOCKED", bootId = before)
        val journal = UidGuardJournal(file)
        val guard = SelectedUidGuard(journal, GuardRootExecutor { _, _ -> fail("Unsafe recovery reached root") }, { after })
        for (record in listOf(baseline.copy(bootId = after), baseline.copy(bootId = null), baseline.copy(phase = "UNKNOWN"),
            baseline.copy(phase = "INTENT"), baseline.copy(ownerUid = 10004), baseline.copy(selectedUids = listOf(10002)))) {
            journal.write(record)
            denied("vpn_boot_reconciliation_required") { guard.restoreAfterBoot(operation, apps, 10001) }
            assertEquals(record, journal.read())
        }
    }
    @Test fun `write ahead intent is durable before the root process starts`() = runBlocking {
        val journal = UidGuardJournal(file)
        var roots = 0
        val guard = SelectedUidGuard(journal, GuardRootExecutor { script, marker ->
            assertEquals("INTENT", UidGuardJournal(file).read()!!.phase)
            assertTrue(script.contains("--uid-owner 10002")); assertFalse(script.contains("--uid-owner 10001"))
            assertTrue(script.contains(marker)); roots++
        })
        val receipt = guard.block(operation, apps, 10001)
        assertEquals("BLOCKED", receipt.phase); assertEquals(1, roots)
        denied("vpn_guard_reconciliation_required") { guard.block(operation, apps, 10001) }
        assertEquals(1, roots)
    }
    @Test fun `a timeout remains unknown after reconstructing the controller`() = runBlocking {
        val journal = UidGuardJournal(file)
        val guard = SelectedUidGuard(journal, GuardRootExecutor { _, _ -> throw java.io.IOException("timeout") })
        denied("vpn_guard_outcome_unknown") { guard.block(operation, apps, 10001) }
        assertEquals("UNKNOWN", UidGuardJournal(file).read()!!.phase)
        val restarted = SelectedUidGuard(UidGuardJournal(file), GuardRootExecutor { _, _ -> fail("Uncertain mutation was retried") })
        denied("vpn_guard_reconciliation_required") { restarted.block(UUID.randomUUID(), apps, 10001) }
        denied("vpn_guard_reconciliation_required") { restarted.release(operation) }
    }
    @Test fun `allow is bound to operation interface index and isolated blackhole table`() = runBlocking {
        val journal = UidGuardJournal(file)
        val scripts = mutableListOf<String>()
        val guard = SelectedUidGuard(journal, GuardRootExecutor { script, _ -> scripts.add(script) })
        guard.block(operation, apps, 10001)
        denied("vpn_guard_reconciliation_required") { guard.allow(UUID.randomUUID(), "tun0", 7) }
        val allowed = guard.allow(operation, "tun0", 7)
        assertEquals("ALLOWED", allowed.phase)
        assertTrue(scripts.last().contains("/sys/class/net/tun0/ifindex"))
        assertTrue(scripts.last().contains("route add default dev tun0 table"))
        assertTrue(scripts.last().contains("-o tun0 -j RETURN"))
        assertTrue(scripts.last().contains("'^default dev tun0"))
        assertFalse(scripts.last().contains("--mark"))
        assertTrue(scripts.first().contains("route add blackhole default table"))
        assertEquals(7, allowed.interfaceIndex)
        val closed = guard.release(operation)
        assertEquals("RELEASED", closed.phase)
        assertTrue(scripts.last().contains("!= '7'"))
        denied("vpn_guard_operation_id_reused") { guard.block(operation, apps, 10001) }
    }
    @Test fun `guard cannot target its control uid or accept shell input`() {
        val record = UidGuardRecord(operation.toString(), listOf(10002), 10001, "ALLOWING", "tun0", 7)
        for (bad in listOf(record.copy(selectedUids = listOf(10001)), record.copy(selectedUids = emptyList()),
            record.copy(interfaceName = "tun0; reboot"), record.copy(operationId = "$(id)"), record.copy(interfaceIndex = -1),
            record.copy(selectedUids = listOf(1000)), record.copy(phase = "anything"))) {
            try { UidGuardPlan.from(bad); fail("Unvalidated shell data accepted") } catch (_: IllegalArgumentException) { }
        }
        val script = UidGuardPlan.from(record.copy(phase = "INTENT", interfaceName = null, interfaceIndex = null)).block()
        assertFalse(script.contains("-P ")); assertFalse(script.contains("FORWARD")); assertFalse(script.contains("-t nat"))
        assertFalse(script.contains("|| true"))
    }
    @Test fun `pause closes tunnel permission while retaining UID blackhole until explicit release`() = runBlocking {
        val scripts = mutableListOf<String>()
        val journal = UidGuardJournal(file)
        val guard = SelectedUidGuard(journal, GuardRootExecutor { script, _ -> scripts.add(script) })
        guard.block(operation, apps, 10001)
        guard.allow(operation, "tun8", 31)
        val paused = guard.pause(operation)
        assertEquals("BLOCKED", paused.phase); assertFalse(paused.allowRules)
        assertEquals(31, paused.interfaceIndex)
        assertTrue(scripts.last().contains("-D ${UidGuardPlan.from(paused).chain} -o tun8"))
        assertFalse(scripts.last().contains("rule del"))
        assertFalse(scripts.last().contains("-D OUTPUT"))
        guard.release(operation)
        assertTrue(scripts.last().contains("uidrange 10002-10002"))
        assertTrue(scripts.last().contains("uidrange 10003-10003"))
        assertEquals("RELEASED", journal.read()!!.phase)
    }
    @Test fun `unreadable or oversized journals cannot become an empty safe state`() {
        file.writeText("not-json")
        denied("vpn_guard_journal_unreadable") { UidGuardJournal(file).read() }
        file.writeText("x".repeat(16385))
        denied("vpn_guard_journal_unreadable") { UidGuardJournal(file).read() }
    }
    @Test fun `new guard never alters any Android packet marks in any lifecycle stage`() {
        val plan = UidGuardPlan.from(UidGuardRecord(operation.toString(), listOf(10002), 10001, "INTENT"))
        assertEquals(4, plan.record.planVersion)
        val record = plan.record.copy(interfaceName = "tun0", interfaceIndex = 7, allowRules = true)
        for (ipv6 in listOf("block", "tunnel")) {
            val selected = record.copy(ipv6 = ipv6)
            val scripts = listOf(plan.block(),
                UidGuardPlan.from(selected.copy(phase = "ALLOWING")).allow(),
                UidGuardPlan.from(selected.copy(phase = "ALLOWED")).verify(true),
                UidGuardPlan.from(selected.copy(phase = "BLOCKING")).pause(),
                UidGuardPlan.from(selected.copy(phase = "RELEASING")).release())
            scripts.forEach { script ->
                assertFalse(script.contains("MARK")); assertFalse(script.contains("--mark"))
                assertFalse(script.contains("mangle")); assertFalse(script.contains("SPV2M_"))
                assertFalse(script.contains("fwmark")); assertFalse(script.contains("0xffffffff"))
                assertTrue(script.contains("uidrange 10002-10002"))
            }
        }
    }
    @Test fun `version three journals are released with their original exact mark rules only`() = runBlocking {
        val record = UidGuardRecord(operation.toString(), listOf(10002), 10001, "ALLOWED", "tun0", 7, planVersion = 3)
        val journal = UidGuardJournal(file); journal.write(record)
        val scripts = mutableListOf<String>()
        val guard = SelectedUidGuard(journal, GuardRootExecutor { script, _ -> scripts.add(script) })
        val released = guard.release(operation)
        assertEquals(3, released.planVersion); assertEquals("RELEASED", released.phase)
        val script = scripts.single()
        assertTrue(script.contains("-C ${UidGuardPlan.from(record).chain} -o tun0 -m mark --mark"))
        assertTrue(script.contains("-t mangle -D OUTPUT -m owner --uid-owner 10002"))
        assertTrue(script.contains("--set-xmark ${UidGuardPlan.from(record).mark}/0x1fe00000"))
        assertTrue(script.contains("!= '7'"))
        guard.block(UUID.randomUUID(), apps, 10001)
        assertEquals(4, journal.read()!!.planVersion)
        assertFalse(scripts.last().contains("mangle"))
    }
    @Test fun `version three plans cannot create or reopen a tunnel`() {
        val legacy = UidGuardRecord(operation.toString(), listOf(10002), 10001, "INTENT", planVersion = 3)
        val actions = listOf<() -> Unit>(
            { UidGuardPlan.from(legacy).block() },
            { UidGuardPlan.from(legacy.copy(phase = "ALLOWING", interfaceName = "tun0", interfaceIndex = 7, allowRules = true)).allow() },
            { UidGuardPlan.from(legacy.copy(phase = "BLOCKING", interfaceName = "tun0", interfaceIndex = 7, allowRules = true)).pause() },
        )
        actions.forEach { action ->
            try { action(); fail("Legacy activation accepted") }
            catch (error: IllegalArgumentException) { assertEquals("vpn_legacy_guard_cleanup_only", error.message) }
        }
    }
    @Test fun `older journal plans cannot be silently reinterpreted for cleanup`() {
        file.writeText("""{"operationId":"$operation","selectedUids":[10002],"ownerUid":10001,"phase":"BLOCKED"}""")
        denied("vpn_guard_journal_unreadable") { UidGuardJournal(file).read() }
        try { UidGuardPlan.from(UidGuardRecord(operation.toString(), listOf(10002), 10001, "BLOCKED", planVersion = 2)); fail() }
        catch (_: IllegalArgumentException) { }
    }

    private class SocketRoot : GuardRootExecutor {
        val commands = mutableListOf<String>()
        override suspend fun selectedVersion() = 6
        override suspend fun execute(script: String, expectedMarker: String) {
            assertTrue(script.endsWith("'$expectedMarker'"))
            commands.add(script)
        }
    }

    @Test fun socketMatcherIsBoundToTheJournalThroughTheWholeSession() = runBlocking {
        val root = SocketRoot()
        val journal = UidGuardJournal(file)
        val guard = SelectedUidGuard(journal, root)
        val blocked = guard.block(operation, apps, 10001)
        assertEquals(6, blocked.planVersion)
        val scope = operation.toString().replace("-", "").take(20)
        val initial = root.commands.single()
        for (uid in apps.uids) {
            assertTrue(initial.indexOf(" pin $scope $uid") in 1 until initial.indexOf("route add blackhole"))
            assertTrue(initial.contains(" verify $scope $uid"))
            for (tool in listOf("iptables", "ip6tables")) {
                assertTrue(initial.contains("$tool -w 2 -t filter -I OUTPUT 1 -m bpf --object-pinned /sys/fs/bpf/sphere_v6_${scope}_$uid "))
            }
        }
        guard.allow(operation, "tun0", 8)
        guard.pause(operation)
        val restored = SelectedUidGuard(UidGuardJournal(file), root)
        restored.release(operation)
        assertEquals("RELEASED", journal.read()!!.phase)
        assertTrue(root.commands.all { " verify $scope " in it && "-m owner" !in it && "${scope}_10001" !in it })
        assertTrue(root.commands.drop(1).all { " pin " !in it })
        assertTrue(root.commands.dropLast(1).all { " unpin " !in it })
        val last = root.commands.last()
        assertTrue(last.indexOf(" unpin $scope ") > last.lastIndexOf("route del blackhole"))
        assertTrue(last.indexOf(" verify $scope ") < last.indexOf("-D OUTPUT"))
        assertFalse(last.contains("rm -"))
    }

    @Test fun matcherProbeFailureHasNoDurableMutationOrAutomaticFallback() = runBlocking {
        val journal = UidGuardJournal(file)
        val root = object : GuardRootExecutor {
            override suspend fun selectedVersion(): Int = throw VpnPreparationException("vpn_guard_probe_unavailable")
            override suspend fun execute(script: String, expectedMarker: String) = fail("mutation attempted")
        }
        denied("vpn_guard_probe_unavailable") { SelectedUidGuard(journal, root).block(operation, apps, 10001) }
        assertNull(journal.read())
    }

    @Test fun matcherRejectsForeignUsersAndNeverChangesBackendOnReboot() = runBlocking {
        val priorBoot = UUID.randomUUID().toString()
        val baseline = UidGuardRecord(operation.toString(), apps.uids.sorted(), 10001, "BLOCKED",
            bootId = priorBoot, planVersion = 6)
        for (bad in listOf(baseline.copy(selectedUids = listOf(110002)), baseline.copy(ownerUid = 110001),
            baseline.copy(selectedUids = listOf(20000)), baseline.copy(selectedUids = listOf(10001)))) {
            try { UidGuardPlan.from(bad); fail("Invalid UID") } catch (_: IllegalArgumentException) { }
        }
        val journal = UidGuardJournal(file)
        journal.write(baseline)
        val boot = UUID.randomUUID().toString()
        val mismatch = SelectedUidGuard(journal, GuardRootExecutor { _, _ -> fail("unexpected root script") }) { boot }
        denied("vpn_boot_reconciliation_required") { mismatch.restoreAfterBoot(operation, apps, 10001) }
        assertEquals(baseline, journal.read())
        val same = SelectedUidGuard(journal, SocketRoot()) { boot }
        assertEquals(6, same.restoreAfterBoot(operation, apps, 10001).planVersion)
    }

    private fun interrupted() = UidGuardRecord(operation.toString(), listOf(10002), 10001, "UNKNOWN",
        lastMutation = "INTENT", bootId = UUID.randomUUID().toString())

    @Test fun explicitRecoveryProvesAnInactiveTargetAndExactOwnershipBeforeMutating() = runBlocking {
        val journal = UidGuardJournal(file)
        val record = interrupted()
        journal.write(record)
        val scripts = mutableListOf<String>()
        val guard = SelectedUidGuard(journal, GuardRootExecutor { script, marker ->
            val stage = if (scripts.isEmpty()) "UNKNOWN" else "RELEASING"
            assertEquals(stage, journal.read()!!.phase)
            assertTrue(marker.endsWith(stage))
            scripts.add(script)
        }) { record.bootId }
        val result = guard.reconcileInterruptedBlock(operation, record.ownerUid)
        assertEquals("RELEASED", result.phase)
        assertEquals(2, scripts.size)
        val first = scripts.first()
        assertTrue("ps -A -o UID" in first)
        assertTrue("ip6tables -w 2 -t filter -S" in first)
        assertTrue("ip -6 rule show" in first)
        assertTrue("ip -6 route show table" in first)
        assertTrue("uidrange 10002-10002" in first)
        assertTrue("blackhole default metric 32760" in first)
        assertTrue("route del" !in first && "rule del" !in first && "-D " !in first && "-X " !in first)
        val release = scripts.last()
        assertTrue(release.indexOf("ps -A -o UID") in 1 until release.indexOf("-D "))
        assertTrue(release.lastIndexOf("ip -4 rule show") > release.indexOf("route del"))
        assertTrue("-D OUTPUT" !in release && "-F " !in release && "ip -6 rule del" !in release)
        assertTrue("ip6tables -w 2 -t filter -D" !in release)
    }

    @Test fun interruptedRecoveryDoesNotClearUnprovedOrChangedState() = runBlocking {
        val journal = UidGuardJournal(file)
        val record = interrupted()
        journal.write(record)
        val reject = SelectedUidGuard(journal, GuardRootExecutor { _, _ ->
            throw java.io.IOException("no proof")
        }) { record.bootId }
        denied("vpn_guard_reconciliation_required") { reject.reconcileInterruptedBlock(operation, record.ownerUid) }
        assertEquals(record, journal.read())
        val changed = record.copy(phase = "BLOCKED")
        val race = SelectedUidGuard(journal, GuardRootExecutor { _, _ -> journal.write(changed) }) { record.bootId }
        denied("vpn_guard_reconciliation_required") { race.reconcileInterruptedBlock(operation, record.ownerUid) }
        assertEquals(changed, journal.read())
    }

    @Test fun recoveryNeverTouchesAnOpenTunnelForeignUidOrLaterMutation() = runBlocking {
        val journal = UidGuardJournal(file)
        val record = interrupted()
        val guard = SelectedUidGuard(journal, GuardRootExecutor { _, _ -> fail("unexpected root access") }) { record.bootId }
        val bad = listOf(record.copy(bootId = null), record.copy(bootId = UUID.randomUUID().toString()),
            record.copy(planVersion = 3), record.copy(planVersion = 6), record.copy(selectedUids = listOf(10002,10003)),
            record.copy(lastMutation = "ALLOWING"), record.copy(lastMutation = "RELEASING"),
            record.copy(allowRules = true), record.copy(interfaceName = "tun2", interfaceIndex = 5),
            record.copy(ownerUid = 10003), record.copy(operationId = UUID.randomUUID().toString()))
        for (invalid in bad) {
            journal.write(invalid)
            denied("vpn_guard_reconciliation_required") { guard.reconcileInterruptedBlock(operation, record.ownerUid) }
            assertEquals(invalid, journal.read())
        }
    }

    @Test fun interruptedRecoveryFailureAfterReleaseIntentRemainsUncertain() = runBlocking {
        val journal = UidGuardJournal(file)
        val record = interrupted()
        journal.write(record)
        val guard = SelectedUidGuard(journal, GuardRootExecutor { _, marker ->
            if (marker.endsWith("RELEASING")) throw java.io.IOException("partial")
        }) { record.bootId }
        denied("vpn_guard_outcome_unknown") { guard.reconcileInterruptedBlock(operation, record.ownerUid) }
        assertEquals(record.copy(lastMutation = "RELEASING"), journal.read())
        denied("vpn_guard_reconciliation_required") { guard.reconcileInterruptedBlock(operation, record.ownerUid) }
    }
}
