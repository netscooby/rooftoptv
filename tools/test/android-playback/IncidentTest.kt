package com.netscooby.rooftoptv
fun main() {
    fun sample(t: Long, p: Long = t, state: Int = 3, wants: Boolean = true, frames: Int? = (p / 40).toInt()) =
        IncidentSample(t, p, 12000, 30000, state, wants, true, wants && state == 3, frames, 0)
    val normal = IncidentWindow()
    for (t in 0L..3600000L step 1000) check(normal.sample(sample(t)) == null)
    check(normal.history.size <= 31)
    normal.transition(3600000)
    check(normal.sample(sample(3601000, 12000, state=2)) == null) // seek/surface grace
    for (t in 3602000L..3608000L step 1000) check(normal.sample(sample(t)) == null)
    check(normal.sample(sample(3609000, state=2)) == "rebuffer")
    val paused = IncidentWindow()
    for (t in 0L..10000 step 1000) paused.sample(sample(t))
    for (t in 11000L..40000 step 1000) check(paused.sample(sample(t, 10000, wants=false)) == null)
    check(paused.sample(sample(41000, 10000, state=2)) == null)
    val frozen = IncidentWindow()
    for (t in 0L..10000 step 1000) frozen.sample(sample(t))
    for (t in 11000L..14000 step 1000) check(frozen.sample(sample(t, frames=250)) == null)
    check(frozen.sample(sample(15000, frames=250)) == "rendered frames stopped while clock advances")
    val stopped = IncidentWindow()
    for (t in 0L..10000 step 1000) stopped.sample(sample(t))
    for (t in 11000L..14000 step 1000) check(stopped.sample(sample(t, p=10000, frames=250)) == null)
    check(stopped.sample(sample(15000, p=10000, frames=250)) == "playback clock stopped")
    val rolling = IncidentWindow()
    for (t in 0L..300000L step 1000) {
        check(rolling.sample(sample(t, p=54000+t%2000, frames=(t/40).toInt()).copy(progressPosition=t)) == null)
    }
    val startup = IncidentWindow()
    for (t in 0L..30000 step 1000) check(startup.sample(sample(t,p=0,state=2,frames=0)) == null)
    println("PASS: bounded hour, rebuffer, pause/resume, seek/surface grace, READY frame freeze, stopped clock, startup")
}
