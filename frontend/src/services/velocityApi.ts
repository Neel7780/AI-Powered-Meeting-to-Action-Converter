import { supabase } from '../lib/supabase';
import { requestApi } from '../lib/api';
import type {
  SprintVelocityData,
  MeetingProgressDiff,
  MeetingSummaryBrief,
  VelocityTrendPoint,
  DiffTaskItem,
} from '../types/velocity';

export const EMPTY_VELOCITY_DATA: SprintVelocityData = {
  workspace_id: '',
  available_meetings: [],
  selected_diff: null,
  trend_history: [],
  chronic_spillovers: [],
  kpis: {
    average_velocity: 0,
    overall_spillover_rate: 0,
    total_meetings_analyzed: 0,
    total_completed_tasks: 0,
    avg_turnaround_days: null,
  },
};

/**
 * Fetch and calculate dynamic Sprint Velocity & Meeting Progress Diff
 */
export async function fetchSprintVelocity(
  workspaceId: string,
  baseMeetingId?: string,
  currentMeetingId?: string
): Promise<SprintVelocityData> {
  if (!workspaceId) {
    return { ...EMPTY_VELOCITY_DATA };
  }

  // 1. Try privileged FastAPI backend endpoint first
  try {
    const params = new URLSearchParams();
    if (baseMeetingId) params.set('base_meeting_id', baseMeetingId);
    if (currentMeetingId) params.set('current_meeting_id', currentMeetingId);
    const qs = params.toString() ? `?${params.toString()}` : '';

    const backendData = await requestApi<SprintVelocityData>(`/api/workspaces/${workspaceId}/velocity${qs}`);
    if (backendData && Array.isArray(backendData.available_meetings)) {
      return backendData;
    }
  } catch (backendErr) {
    console.warn('Backend velocity endpoint not reachable, attempting direct Supabase query:', backendErr);
  }

  // 2. Client-side fallback via Supabase (Real workspace data)
  try {
    // 1. Fetch all meetings in workspace ordered chronologically ascending
    const { data: meetingsData, error: meetingsError } = await supabase
      .from('meetings')
      .select('id, title, starts_at, created_at')
      .eq('workspace_id', workspaceId)
      .order('starts_at', { ascending: true });

    if (meetingsError) {
      throw new Error(meetingsError.message || 'Failed to load workspace meetings');
    }

    if (!meetingsData || meetingsData.length === 0) {
      return {
        ...EMPTY_VELOCITY_DATA,
        workspace_id: workspaceId,
      };
    }

    // 2. Fetch all tasks in workspace
    const { data: tasksData, error: tasksError } = await supabase
      .from('tasks')
      .select(`
        id,
        meeting_id,
        title,
        description,
        status,
        priority,
        deadline_utc,
        completed_at,
        created_at,
        blocked_by,
        external_owner_label,
        source_excerpt,
        task_assignees (
          user_id,
          is_primary,
          profiles (
            id,
            display_name,
            avatar_url
          )
        )
      `)
      .eq('workspace_id', workspaceId);

    if (tasksError || !tasksData) {
      throw new Error(tasksError?.message || 'Failed to load workspace tasks');
    }

    const taskMap = new Map<string, any>();
    tasksData.forEach((t) => taskMap.set(t.id, t));

    // Map raw task into DiffTaskItem
    const mapDiffTask = (t: any): DiffTaskItem => {
      const primaryAssignee = t.task_assignees?.find((a: any) => a.is_primary) || t.task_assignees?.[0];
      const assigneeName = primaryAssignee?.profiles?.display_name || t.external_owner_label || 'Unassigned';
      const blockedTask = t.blocked_by ? taskMap.get(t.blocked_by) : null;

      return {
        id: t.id,
        title: t.title,
        description: t.description,
        status: t.status,
        priority: t.priority,
        deadline_utc: t.deadline_utc,
        completed_at: t.completed_at,
        created_at: t.created_at,
        blocked_by: t.blocked_by,
        blocked_by_title: blockedTask?.title,
        assignee_name: assigneeName,
        assignee_avatar: primaryAssignee?.profiles?.avatar_url,
        execution_type: t.external_owner_label === 'AI Agent' ? 'agent' : 'human',
        source_excerpt: t.source_excerpt,
        meeting_id: t.meeting_id,
      };
    };

    // 3. Compute meeting briefs
    const meetingBriefs: MeetingSummaryBrief[] = meetingsData.map((m) => {
      const mTasks = tasksData.filter((t) => t.meeting_id === m.id);
      const total = mTasks.length;
      const completed = mTasks.filter((t) => t.status === 'done').length;
      const spillover = total - completed;
      const rate = total > 0 ? Math.round((completed / total) * 1000) / 10 : 100;

      return {
        id: m.id,
        title: m.title,
        starts_at: m.starts_at || m.created_at,
        total_tasks: total,
        completed_tasks: completed,
        spillover_tasks: spillover,
        velocity_rate: rate,
      };
    });

    // 4. Select Target Comparison Meetings
    let baseMtg = meetingsData[0];
    let currMtg = meetingsData[meetingsData.length - 1];

    if (baseMeetingId && currentMeetingId) {
      baseMtg = meetingsData.find((m) => m.id === baseMeetingId) || baseMtg;
      currMtg = meetingsData.find((m) => m.id === currentMeetingId) || currMtg;
    } else if (meetingsData.length >= 2) {
      // By default compare the last two consecutive meetings
      baseMtg = meetingsData[meetingsData.length - 2];
      currMtg = meetingsData[meetingsData.length - 1];
    }

    // Base meeting tasks
    const baseTasksRaw = tasksData.filter((t) => t.meeting_id === baseMtg.id);
    const currTasksRaw = tasksData.filter((t) => t.meeting_id === currMtg.id);

    const completedTasks: DiffTaskItem[] = baseTasksRaw
      .filter((t) => t.status === 'done')
      .map(mapDiffTask);

    const carriedOverTasks: DiffTaskItem[] = baseTasksRaw
      .filter((t) => t.status !== 'done')
      .map((t) => {
        const item = mapDiffTask(t);
        item.spillover_count = 1;
        return item;
      });

    const newActionItems: DiffTaskItem[] = currTasksRaw.map(mapDiffTask);

    const baseTotal = baseTasksRaw.length || 1;
    const velocityScore = Math.round((completedTasks.length / baseTotal) * 1000) / 10;
    const spilloverRate = Math.round((carriedOverTasks.length / baseTotal) * 1000) / 10;

    const baseTime = new Date(baseMtg.starts_at || baseMtg.created_at).getTime();
    const currTime = new Date(currMtg.starts_at || currMtg.created_at).getTime();
    const daysBetween = Math.max(1, Math.round(Math.abs(currTime - baseTime) / (1000 * 60 * 60 * 24)));

    const selectedDiff: MeetingProgressDiff = {
      base_meeting: {
        id: baseMtg.id,
        title: baseMtg.title,
        starts_at: baseMtg.starts_at || baseMtg.created_at,
      },
      current_meeting: {
        id: currMtg.id,
        title: currMtg.title,
        starts_at: currMtg.starts_at || currMtg.created_at,
      },
      completed_tasks: completedTasks,
      carried_over_tasks: carriedOverTasks,
      new_action_items: newActionItems,
      velocity_score: velocityScore,
      spillover_rate: spilloverRate,
      days_between_meetings: daysBetween,
    };

    // 5. Build Trend History
    const trendHistory: VelocityTrendPoint[] = meetingsData.map((m) => {
      const mTasks = tasksData.filter((t) => t.meeting_id === m.id);
      const planned = mTasks.length;
      const done = mTasks.filter((t) => t.status === 'done').length;
      const carried = planned - done;
      const vPct = planned > 0 ? Math.round((done / planned) * 100) : 100;
      const dateObj = new Date(m.starts_at || m.created_at);
      const dateLabel = dateObj.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });

      return {
        meeting_id: m.id,
        meeting_title: m.title,
        date_label: dateLabel,
        planned_tasks: planned,
        completed_tasks: done,
        carried_over: carried,
        velocity_percentage: vPct,
      };
    });

    // 6. Find Chronic Spillovers (tasks older than 7 days still open or blocked)
    const sevenDaysAgo = Date.now() - 7 * 86400000;
    const chronicSpillovers: DiffTaskItem[] = tasksData
      .filter((t) => t.status !== 'done' && new Date(t.created_at).getTime() < sevenDaysAgo)
      .slice(0, 5)
      .map((t) => {
        const item = mapDiffTask(t);
        item.spillover_count = 2;
        return item;
      });

    // 7. Calculate aggregate KPIs
    const totalDone = tasksData.filter((t) => t.status === 'done').length;
    const totalTasks = tasksData.length || 1;
    const overallVelocity = Math.round((totalDone / totalTasks) * 1000) / 10;

    const turnaroundDurations = tasksData
      .filter((t) => t.status === 'done' && t.completed_at && t.created_at)
      .map((t) => {
        const completedMs = new Date(t.completed_at).getTime();
        const createdMs = new Date(t.created_at).getTime();
        if (Number.isNaN(completedMs) || Number.isNaN(createdMs)) return null;
        return Math.max(0, (completedMs - createdMs) / 86400000);
      })
      .filter((d): d is number => d !== null);

    const avgTurnaroundDays =
      turnaroundDurations.length > 0
        ? Math.round((turnaroundDurations.reduce((sum, d) => sum + d, 0) / turnaroundDurations.length) * 10) / 10
        : null;

    return {
      workspace_id: workspaceId,
      available_meetings: meetingBriefs,
      selected_diff: selectedDiff,
      trend_history: trendHistory,
      chronic_spillovers: chronicSpillovers,
      kpis: {
        average_velocity: overallVelocity,
        overall_spillover_rate: Math.round((100 - overallVelocity) * 10) / 10,
        total_meetings_analyzed: meetingsData.length,
        total_completed_tasks: totalDone,
        avg_turnaround_days: avgTurnaroundDays,
      },
    };
  } catch (err) {
    console.error('Error fetching velocity data:', err);
    throw err instanceof Error ? err : new Error('Failed to load sprint velocity metrics.');
  }
}

/**
 * 1-Click Carryover action: Reassign or rollover an unfinished task to a new meeting
 */
export async function rolloverTaskToMeeting(
  workspaceId: string,
  taskId: string,
  targetMeetingId: string
): Promise<boolean> {
  // 1. Try privileged FastAPI backend endpoint first (Compliant with column-level security)
  try {
    await requestApi(`/api/workspaces/${workspaceId}/tasks/${taskId}/rollover`, {
      method: 'POST',
      body: JSON.stringify({ target_meeting_id: targetMeetingId }),
    });
    return true;
  } catch (backendErr) {
    console.warn('Backend rollover endpoint failed, attempting direct Supabase fallback:', backendErr);
  }

  // 2. Direct fallback
  try {
    const { error } = await supabase
      .from('tasks')
      .update({
        meeting_id: targetMeetingId,
        updated_at: new Date().toISOString(),
      })
      .eq('id', taskId);

    if (error) throw error;
    return true;
  } catch (err) {
    console.error('Failed to rollover task:', err);
    return false;
  }
}

