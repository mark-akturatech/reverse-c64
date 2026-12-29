// basic: the first line's link is broken (points nowhere useful); its SYS still counts
* = $0801
        .word $0000, 10
        .byte $9e
        .text "2064"
        .byte 0
        .byte 0, 0
* = $0810
start:  inc $d020
        rts
