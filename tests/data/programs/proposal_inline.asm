// proposals: a callee that steps its return address over two argument bytes with TSX and
// INC $0101,X; the bytes after the JSR decode as instructions but are arguments
BasicUpstart2(start)
start:  jsr skip2
args:   .byte $a9, $60
after:  inc $d020
        rts
skip2:  tsx
bump:   inc $0101,x
        inc $0101,x
        rts
