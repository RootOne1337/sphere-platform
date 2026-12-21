package com.sphereplatform.agent.ui

import com.sphereplatform.agent.ui.InitialAccessPlan.Step
import org.junit.Assert.*
import org.junit.Test

class InitialAccessPlanTest {
    private val plan = InitialAccessPlan()

    @Test fun onlyAnUnseenFreshLauncherCanStartTheFlow() {
        assertTrue(InitialAccessPlan.eligible(true, true, false, false))
        assertFalse(InitialAccessPlan.eligible(false, true, false, false))
        assertFalse(InitialAccessPlan.eligible(true, false, false, false))
        assertFalse(InitialAccessPlan.eligible(true, true, true, false))
        assertFalse(InitialAccessPlan.eligible(true, true, false, true))
    }

    @Test fun firstUseSerializesIndependentPromptsAndEndsWithScreenAccess() {
        for (step in listOf(Step.NOTIFICATIONS, Step.VPN, Step.CONTROL, Step.SCREEN)) {
            assertEquals(step, plan.next(true, true, true, true))
            assertNull(plan.next(true, true, true, true))
            assertTrue(plan.resolved(step))
            assertFalse(plan.resolved(step))
        }
        assertEquals(Step.COMPLETE, plan.next(true, true, true, true))
        assertNull(plan.next(true, true, true, true))
        assertFalse(plan.resolved(Step.COMPLETE))
    }

    @Test fun existingGrantsAreNotRequestedAndLateCallbacksCannotSkipAChoice() {
        assertEquals(Step.CONTROL, plan.next(false, false, true, true))
        assertFalse(plan.resolved(Step.VPN))
        assertEquals(Step.CONTROL, plan.pending)
        assertTrue(plan.resolved(Step.CONTROL))
        assertEquals(Step.SCREEN, plan.next(false, false, true, true))
    }

    @Test fun rejectionIsNotReplayedAndBlockedNotificationsPreventProjection() {
        assertEquals(Step.NOTIFICATIONS, plan.next(true, true, true, true))
        assertTrue(plan.resolved(Step.NOTIFICATIONS))
        assertEquals(Step.VPN, plan.next(true, true, false, true))
        assertTrue(plan.resolved(Step.VPN))
        assertEquals(Step.CONTROL, plan.next(true, true, false, true))
        assertTrue(plan.resolved(Step.CONTROL))
        assertEquals(Step.COMPLETE, plan.next(true, true, false, true))
    }

    @Test fun lossOfAuthenticationEndsSetupWithoutAnotherPrompt() {
        assertEquals(Step.NOTIFICATIONS, plan.next(true, true, true, true))
        plan.resolved(Step.NOTIFICATIONS)
        assertEquals(Step.COMPLETE, plan.next(true, true, true, false))
        assertNull(plan.next(false, true, true, true))
    }
}
