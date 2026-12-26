package android.net
class Uri private constructor(val path: String?) {
    companion object { fun parse(value: String) = Uri(java.net.URI(value).path) }
}
