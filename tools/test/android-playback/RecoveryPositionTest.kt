package com.netscooby.rooftoptv
fun main() {
    val old = listOf(ResumeSegment("seg_40.ts",0,4000),ResumeSegment("seg_41.ts",4000,4000),ResumeSegment("seg_42.ts",8000,4000))
    val point = saveResumePoint("boot/live/gen",40,old,6500)!!
    check(point.sequence==41L && point.offsetMs==2500L)
    val rolled = listOf(ResumeSegment("seg_41.ts",0,4000),ResumeSegment("seg_42.ts",4000,4000),ResumeSegment("seg_43.ts",8000,4000))
    check(resumePosition(point,"boot/live/gen",41,rolled)==2500L)
    check(resumePosition(point,"boot/live/new",41,rolled)==null)
    check(resumePosition(point,"restarted/live/gen",41,rolled)==null)
    check(resumePosition(point,"boot/live/gen",42,rolled.drop(1))==null)
    check(resumePosition(point,"boot/live/gen",41,listOf(ResumeSegment("different.ts",0,4000)))==null)
    check(resumePosition(point,"boot/live/gen",41,listOf(ResumeSegment("seg_41.ts",0,2000)))==null)
    check(saveResumePoint(null,40,old,6500)==null)
    val boundary = saveResumePoint("boot/live/gen",40,old,12000)!!
    check(resumePosition(boundary,"boot/live/gen",41,rolled)==8000L)
    check(resumePosition(boundary,"boot/live/gen",40,old)==null)
    check(saveResumePoint("boot/live/gen",40,old,12001)==null)
    check(resumePosition(saveResumePoint("boot/live/gen",40,old,0)!!,"boot/live/gen",40,old)==0L)
    println("PASS saved segment/subsegment resume, rolling windows, changed boot/generation, expired/replaced content, bounds and zero position")
}
