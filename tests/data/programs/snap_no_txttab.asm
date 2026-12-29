// snapshot: zero page holds the post-boot $00/$01 bytes ($2F, $37) but TXTTAB ($2B/$2C) is
// zero. Read as a BASIC line at $0000, those bytes link to $372F and would claim $0000-$3731,
// burying the code at $1000 and the label it needs
* = $0000
        .byte $2f, $37
* = $1000
start:  inc $d020
        jmp start
