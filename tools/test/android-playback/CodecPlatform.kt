package android.os
object Build { object VERSION { var SDK_INT=34 } }
class Bundle() {
    val values=mutableMapOf<String,Float>()
    constructor(other: Bundle):this() { values.putAll(other.values) }
    fun remove(key: String) { values.remove(key) }
    val isEmpty get()=values.isEmpty()
}
